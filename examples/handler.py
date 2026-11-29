"""Example webhook handler for `groundhog run --handler-url`. It needs PORT and GROUNDHOG_SERVICES_URL."""
import json
import os
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import quote
from urllib.request import Request, urlopen

SERVICES = os.environ["GROUNDHOG_SERVICES_URL"]


def call(path, body=None):  # GET, or POST when there is a body; a 4xx or 5xx answer raises HTTPError
    data = None if body is None else json.dumps(body).encode()
    with urlopen(Request(SERVICES + path, data, {"Content-Type": "application/json"}), timeout=10) as answer:
        return json.load(answer)


def handle(kind, order_id, again=True):  # returns the status: 200 done, 422 refused, 503 send the event again
    try:
        order = call(f"/orders/{quote(order_id, safe='')}")
        if kind == "payment.refunded" and order["status"] != "cancelled":
            call(f"/orders/{quote(order_id, safe='')}/cancel", {"reason": "payment refunded"})
        elif kind in ("payment.received", "payment.confirmed"):
            if order["status"] == "awaiting_payment":
                order = call(f"/orders/{quote(order_id, safe='')}/fulfil", {})
            if order["status"] == "fulfilled" and not order.get("confirmation_sent_at"):
                call("/emails", {"order_id": order_id, "template": "order_confirmation"})
        return 200
    except OSError as error:  # an HTTPError carries the status; any other OSError means no answer came
        refused = getattr(error, "code", 503) // 100 == 4  # else the write may have landed: read again
        return 422 if refused else handle(kind, order_id, again=False) if again else 503


class Webhook(BaseHTTPRequestHandler):
    def do_POST(self):
        event = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.send_response(handle(event["type"], event["data"]["order_id"]))
        self.end_headers()


HTTPServer(("127.0.0.1", int(os.environ["PORT"])), Webhook).serve_forever()
