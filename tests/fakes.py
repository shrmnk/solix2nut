"""Shared fakes for tests. Nothing here touches a real InfluxDB, the real
Anker cloud, or a real MQTT broker. Fixture values are obviously fake."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LATEST_CSV = (
    "#datatype,string,long,dateTime:RFC3339,dateTime:RFC3339,"
    "dateTime:RFC3339,string,double,string,string\n"
    "#group,false,false,true,true,false,false,false,true,true\n"
    "#default,_result,,,,,,,,\n"
    ",result,table,_start,_stop,_time,_field,_value,device_sn,station_model\n"
    ",,0,2026-12-01T00:00:00Z,2026-12-13T00:00:00Z,2026-12-13T00:00:00Z,"
    "soc_percent,62.0,TESTSN0000,A1763\n"
    ",,0,2026-12-01T00:00:00Z,2026-12-13T00:00:00Z,2026-12-13T00:00:00Z,"
    "ac_input_watts,0.0,TESTSN0000,A1763\n"
    ",,0,2026-12-01T00:00:00Z,2026-12-13T00:00:00Z,2026-12-13T00:00:00Z,"
    "ac_output_watts,150.0,TESTSN0000,A1763\n"
    ",,0,2026-12-01T00:00:00Z,2026-12-13T00:00:00Z,2026-12-13T00:00:00Z,"
    "charge_state,discharging,TESTSN0000,A1763\n"
    ",,0,2026-12-01T00:00:00Z,2026-12-13T00:00:00Z,2026-12-13T00:00:00Z,"
    "working_status,1,TESTSN0000,A1763\n"
)

RANGE_CSV = (
    "#datatype,string,long,dateTime:RFC3339,dateTime:RFC3339,"
    "dateTime:RFC3339,string,double,string\n"
    "#group,false,false,true,true,false,false,false,true\n"
    "#default,_result,,,,,,\n"
    ",result,table,_start,_stop,_time,_field,_value,device_sn\n"
    ",,0,2026-12-13T00:00:00Z,2026-12-13T02:00:00Z,2026-12-13T00:00:00Z,"
    "soc_percent,60.0,TESTSN0000\n"
    ",,0,2026-12-13T00:00:00Z,2026-12-13T02:00:00Z,2026-12-13T00:00:00Z,"
    "ac_output_watts,100.0,TESTSN0000\n"
    ",,0,2026-12-13T00:00:00Z,2026-12-13T02:00:00Z,2026-12-13T01:00:00Z,"
    "soc_percent,55.0,TESTSN0000\n"
    ",,0,2026-12-13T00:00:00Z,2026-12-13T02:00:00Z,2026-12-13T01:00:00Z,"
    "ac_output_watts,120.0,TESTSN0000\n"
)

EMPTY_CSV = (
    "#datatype,string,long,dateTime:RFC3339,string,string\n"
    "#group,false,false,true,false,false\n"
    "#default,_result,,,\n"
    ",result,table,_start,_field,_value\n"
)


class FakeInfluxHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _body(self):
        length = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(length) if length else b""

    def do_GET(self):
        server = self.server
        if self.path == "/health":
            payload = b'{"status":"pass"}'
            self.send_response(200)
        elif self.path.startswith("/api/v2/buckets"):
            payload = json.dumps({"buckets": [{
                "name": server.bucket_name,
                "retentionRules": [{"everySeconds": server.retention_seconds,
                                    "type": "expire"}]}]}).encode()
            self.send_response(200)
        else:
            payload = b"{}"
            self.send_response(404)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_POST(self):
        server = self.server
        body = self._body()
        if self.path.startswith("/api/v2/write"):
            if server.fail_writes:
                # Failed writes are NOT recorded: the server never
                # accepted them. (Recording before the failure check
                # made every failure look like a successful write.)
                self._body()
                self.send_response(500)
                payload = b"error"
            else:
                server.writes.append(body.decode("utf-8", errors="replace"))
                self.send_response(204)
                payload = b""
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return
        if self.path.startswith("/api/v2/query"):
            server.queries.append(body.decode("utf-8", errors="replace"))
            csv_text = server.query_csv
            payload = csv_text.encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/csv")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return
        self.send_response(404)
        self.send_header("Content-Length", "0")
        self.end_headers()


class FakeInfluxServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address=("127.0.0.1", 0), query_csv=LATEST_CSV,
                 retention_seconds=45 * 86400):
        super().__init__(address, FakeInfluxHandler)
        self.writes = []
        self.queries = []
        self.query_csv = query_csv
        self.retention_seconds = retention_seconds
        self.bucket_name = "test-bucket"
        self.fail_writes = False
        self._thread = threading.Thread(target=self.serve_forever, daemon=True)
        self._thread.start()

    @property
    def url(self):
        return "http://127.0.0.1:{}".format(self.server_address[1])

    def stop(self):
        self.shutdown()
        self.server_close()


class FakeMqttClient:
    """Records publishes; never touches a network socket."""

    def __init__(self):
        self.publishes = []
        self.connected = False
        self.username = None

    def tls_set(self, *args, **kwargs):
        pass

    def username_pw_set(self, username, password=None):
        self.username = username

    def connect(self, host, port, keepalive=60):
        self.connected = True
        self.host = host
        self.port = port
        return 0

    def loop_start(self):
        pass

    def publish(self, topic, payload, qos=0, retain=False):
        self.publishes.append(
            {"topic": topic, "payload": payload, "qos": qos, "retain": retain})
        return None

    def disconnect(self):
        self.connected = False
