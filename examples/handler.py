"""Example webhook handler for `groundhog run --handler-url`. It needs PORT and GROUNDHOG_SERVICES_URL."""
import json
import os
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen

SERVICES = os.environ["GROUNDHOG_SERVICES_URL"]


def call(path, body=None):  # GET, or POST when there is a body; a 4xx or 5xx answer raises HTTPError
    data = None if body is None else json.dumps(body).encode()
    with urlopen(Request(SERVICES + path, data, {"Content-Type": "application/json"}), timeout=10) as answer:
        return json.load(answer)


def handle(kind, order_id, again=True):  # returns the reply: 200 done, 422 refused, 503 send the event again
    try:
        order = call(f"/orders/{order_id}")
        if kind == "payment.refunded" and order["status"] != "cancelled":
            call(f"/orders/{order_id}/cancel", {"reason": "payment refunded"})
        elif kind in ("payment.received", "payment.confirmed"):
            if order["status"] == "awaiting_payment":
                order = call(f"/orders/{order_id}/fulfil", {})
            if order["status"] == "fulfilled" and not order.get("confirmation_sent_at"):
                call("/emails", {"order_id": order_id, "template": "order_confirmation"})
        return 200
    except HTTPError as error:
        refused = error.code < 500  # after a 5xx or a timeout the write may have landed: read the order again
        return 422 if refused else handle(kind, order_id, again=False) if again else 503


class Webhook(BaseHTTPRequestHandler):
    def do_POST(self):
        event = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.send_response(handle(event["type"], event["data"]["order_id"]))
        self.end_headers()


HTTPServer(("127.0.0.1", int(os.environ["PORT"])), Webhook).serve_forever()
