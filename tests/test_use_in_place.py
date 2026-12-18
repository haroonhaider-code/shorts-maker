import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import server
from fastapi.testclient import TestClient
client = TestClient(server.app, raise_server_exceptions=False)

def test_local_check_and_browse(tmp_path):
    v = tmp_path / "bari video.mp4"; v.write_bytes(b"x"*2048)
    r = client.post("/api/local-file/check", data={"local_path": str(v)})
    assert r.status_code == 200 and "copy nahi" in r.json()["message"]
    r = client.get("/api/local-browse", params={"path": str(tmp_path)})
    assert r.status_code == 200
    assert any(x["name"] == "bari video.mp4" for x in r.json()["videos"])
    r = client.post("/api/local-file/check", data={"local_path": str(tmp_path/"nahi.mp4")})
    assert r.status_code == 400

def test_cleanup_only_storage(tmp_path, monkeypatch):
    out = tmp_path/"outputs"; out.mkdir()
    big = out/"purani.mp4"; big.write_bytes(b"x"*(2*1024*1024))
    monkeypatch.setattr(server.app_module, "OUTPUT_DIR", out)
    monkeypatch.setattr(server.app_module, "VIDEOS_DIR", tmp_path/"v")
    monkeypatch.setattr(server, "UPLOADS_DIR", tmp_path/"u")
    r = client.get("/api/disk-cleanup"); assert r.status_code == 200
    assert any(i["name"]=="purani.mp4" for i in r.json()["items"])
    r = client.post("/api/disk-cleanup/delete",
                    data={"kind":"export","name":"../purani.mp4"})
    assert r.status_code == 400 and big.exists()
    r = client.post("/api/disk-cleanup/delete",
                    data={"kind":"export","name":"purani.mp4"})
    assert r.status_code == 200 and not big.exists()

def test_find_hooks_in_place_no_copy(tmp_path, monkeypatch):
    import app as app_module
    v = tmp_path/"huge.mp4"; v.write_bytes(b"x"*4096)
    # probe fails after copy stage; in-place must not copy to videos
    before = set(os.listdir(app_module.VIDEOS_DIR))
    state, status, *_ = app_module.handle_find_hooks(
        str(v), "", "auto", False, use_in_place=True)
    after = set(os.listdir(app_module.VIDEOS_DIR))
    assert "huge.mp4" not in (after-before)
    assert v.exists()
