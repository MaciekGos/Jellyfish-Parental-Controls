"""
broker_test_server.py - broker_core jako OSOBNY proces nasłuchujący na TCP
(zamiast nazwanego potoku Windows) - do testów automatycznych. Tożsamość
wołającego (SID, administrator) podaje test w polu "_caller"; w prawdziwym
brokerze ustala ją broker_server.py z tokenu połączonego klienta.
    python broker_test_server.py PORT DATA_DIR
"""
import json, os, socketserver, sys, threading
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ["JELLYFISHPC_SECRETS_BACKEND"] = "test"
port, data_dir = int(sys.argv[1]), sys.argv[2]
import broker_core, appwrite_direct as ad  # noqa
broker_core.FILE_MAP.update({n: os.path.join(data_dir, f"{n}.json") for n in ("global_settings", "accounts", "firebase", "settings")})
ad.CONFIG_PATH = broker_core.FILE_MAP["firebase"]
ad.set_mode("direct")
ad.use_shared_connections()
import broker_client  # noqa
broker_client.CONFIG_FILE_MAP.update(broker_core.FILE_MAP)
broker = broker_core.Broker()

class H(socketserver.StreamRequestHandler):
    def handle(self):
        line = self.rfile.readline()
        req = json.loads(line)
        c = req.pop("_caller", {})
        if req.get("op") == "_test_reset_renewal_throttle":
            ad._renew.update(last=0.0)
            out = json.dumps({"ok": True}).encode()
        elif req.get("op") == "_test_startup_migration":
            out = json.dumps({"ok": True, "changed": broker.startup_migration()}).encode()
        else:
            out = broker.handle(json.dumps(req).encode(), broker_core.Caller(c.get("sid"), c.get("admin")))
        self.wfile.write(out + b"\n")

class S(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

print("broker test server", port, flush=True)
S(("127.0.0.1", port), H).serve_forever()
