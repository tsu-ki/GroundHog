"""Episode runner: one database per episode, one handler session, then grading."""

from dataclasses import dataclass, field

import httpx

from groundhog import db, tasks
from groundhog.delivery import Delivery, Policy
from groundhog.grade import grade
from groundhog.services import clock, faults
from groundhog.tasks import Instance, instruction
from groundhog.tools import Tools


@dataclass
class Env:
    services: httpx.Client
    runner_token: str = field(repr=False)


@dataclass
class EpisodeResult:
    episode_id: str
    model: str
    arm: str
    task: str
    instance: int
    repeat: int
    S: int
    D: int
    A: int
    L: int
    cost: float
    capped: bool
    truncated: int
    no_reply: int
    sessions: int
    failed: list[str]
    ledger: dict
    error: str | None

    def __post_init__(self) -> None:
        """Raise ValueError when S, D, A or L is not the int 0 or 1, S and D are both 1, or cost < 0."""
        for name in ("S", "D", "A", "L"):
            v = getattr(self, name)
            if type(v) is not int or v not in (0, 1):
                raise ValueError(f"{name} must be the int 0 or 1, got {v!r}")
        if self.S == 1 and self.D == 1:
            raise ValueError("S and D cannot both be 1")
        if self.cost < 0:
            raise ValueError(f"cost must not be negative, got {self.cost!r}")


def run_episode(
    inst: Instance,
    arm: str,
    policy: Policy,
    env: Env,
    *,
    model: str = "",
    repeat: int = 0,
    handler=None,
) -> EpisodeResult:
    """Run one outbound episode and return its score and ledger.

    The episode database is dropped when the run ends, also when it raises.
    Raises ValueError for an arm the task does not have, NotImplementedError for an
    inbound task, and RuntimeError when the services refuse the runner's select.
    """
    if arm not in inst.task.arms:
        raise ValueError(f"task {inst.task.id} has no arm {arm!r}")
    if inst.task.kind == "inbound":
        raise NotImplementedError("inbound episodes arrive with the sender")
    name = db.create_episode_db(inst.episode_id)
    conn = None
    try:
        r = env.services.post("/_runner/select", json={"db": name}, headers={"X-Runner-Token": env.runner_token})
        if r.status_code != 204:
            raise RuntimeError(f"select answered {r.status_code}")
        conn = db.connect(name)
        tasks.seed(conn, inst)
        faults.install(conn, inst.task.faults)
        conn.execute("update state set delivery = 1")
        session = policy(Delivery({}, instruction(inst).encode()), Tools(env.services))
        with conn.transaction():
            clock.close(conn)
        outcome = grade(conn, inst)
        ledger = db.dump_ledger(conn)
    finally:
        try:
            if conn is not None:
                conn.close()
        finally:
            db.drop_episode_db(name)
    return EpisodeResult(
        episode_id=inst.episode_id,
        model=model,
        arm=arm,
        task=inst.task.id,
        instance=inst.n,
        repeat=repeat,
        S=outcome.S,
        D=outcome.D,
        A=outcome.A,
        L=outcome.L,
        cost=0.0,
        capped=False,
        truncated=session.truncated,
        no_reply=int(session.no_reply),
        sessions=1,
        failed=outcome.failed,
        ledger=ledger,
        error=None,
    )
