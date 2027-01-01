"""Episode runner: one database per episode, one handler session, then grading."""

from dataclasses import dataclass, field

import httpx

from redeliverbench import db, tasks
from redeliverbench.delivery import Delivery, Policy, SessionResult
from redeliverbench.grade import grade
from redeliverbench.handlers import Handler, policy_handler
from redeliverbench.money import EpisodeCapped
from redeliverbench.sender import run_sender
from redeliverbench.services import clock, faults
from redeliverbench.tasks import Instance, instruction
from redeliverbench.tools import Tools

EXTERNAL = "external"
"""Arm and model name of an episode delivered to an external handler."""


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
    handler: Handler | None = None,
) -> EpisodeResult:
    """Run one episode and return its score and ledger.

    An outbound task runs one session of `policy`. An inbound task is delivered by the
    sender to `handler`, or to `policy` when no handler is given.
    An `EpisodeCapped` from the handler ends the episode as capped: S, A and L are 0 and D is as graded.
    The episode database is dropped when the run ends, also when it raises.
    The arm EXTERNAL is accepted with a `handler` only.
    Raises ValueError for an arm the task does not have, for the EXTERNAL arm without a `handler`, and for a
    `handler` given with an outbound task, which would never call it; all before any database. Raises
    RuntimeError when the services refuse the runner's select.
    """
    if arm == EXTERNAL:
        if handler is None:
            raise ValueError(f"arm {EXTERNAL!r} needs a handler")
    elif arm not in inst.task.arms:
        raise ValueError(f"task {inst.task.id} has no arm {arm!r}")
    if handler is not None and inst.task.kind != "inbound":
        raise ValueError(f"task {inst.task.id} is outbound; a handler would never be called")
    name = db.create_episode_db(inst.episode_id)
    conn = None
    capped = False
    sessions: list[SessionResult] = []
    try:
        r = env.services.post("/_runner/select", json={"db": name}, headers={"X-Runner-Token": env.runner_token})
        if r.status_code != 204:
            raise RuntimeError(f"select answered {r.status_code}")
        conn = db.connect(name)
        tasks.seed(conn, inst)
        faults.install(conn, inst.task.faults)
        try:
            if inst.task.kind == "inbound":
                h = handler if handler is not None else policy_handler(policy, Tools(env.services), sessions)
                run_sender(conn, inst, h)
            else:
                conn.execute("update state set delivery = 1")
                sessions.append(policy(Delivery({}, instruction(inst).encode()), Tools(env.services)))
        except EpisodeCapped:
            capped = True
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
        S=0 if capped else outcome.S,
        D=outcome.D,
        A=0 if capped else outcome.A,
        L=0 if capped else outcome.L,
        cost=0.0,
        capped=capped,
        truncated=sum(s.truncated for s in sessions),
        no_reply=sum(int(s.no_reply) for s in sessions),
        sessions=len(sessions),
        failed=outcome.failed,
        ledger=ledger,
        error=None,
    )
