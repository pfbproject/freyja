"""Backups to a second place (OneDrive, Google Drive, any folder)."""
from pathlib import Path


def test_second_folder_gets_copies_and_documents(api, tmp_path):
    import core
    st = api.get("/backup/status")
    assert st["dir2"] == ""
    # a document in data/files must travel with the database
    fdir = core.DB_PATH.resolve().parent / "files" / "third" / "TESTBAK"
    fdir.mkdir(parents=True, exist_ok=True)
    (fdir / "note.txt").write_text("hello", encoding="utf-8")
    cloud = tmp_path / "OneDrive"
    cloud.mkdir()
    st = api.put("/backup/settings", {"dir2": str(cloud)})
    assert st["dir2"] == str(cloud) and st["dir2_ok"] and st["last_second"]
    target = cloud / "Freyja backups"
    assert list(target.glob(Path(core.DB_PATH).stem + "-*.db"))
    assert (target / "files" / "third" / "TESTBAK" / "note.txt").read_text(encoding="utf-8") == "hello"
    st = api.post("/backup/now")
    assert st["last_second"] and not st["error"] and list(target.glob("*.db"))
    api.put("/backup/settings", {"dir2": ""})
    assert api.get("/backup/status")["dir2"] == ""


def test_second_folder_must_exist_and_be_elsewhere(api, tmp_path):
    import core
    assert "does not exist" in api.fails("PUT", "/backup/settings", {"dir2": str(tmp_path / "nope")})
    assert "full path" in api.fails("PUT", "/backup/settings", {"dir2": "relative/folder"})
    assert "outside" in api.fails("PUT", "/backup/settings", {"dir2": str(core.DB_PATH.resolve().parent)})


def test_places_finds_cloud_folders(api, monkeypatch, tmp_path):
    import backups
    (tmp_path / "Dropbox").mkdir()
    (tmp_path / "OneDrive - PFB").mkdir()
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.delenv("OneDrive", raising=False)
    names = {p["name"] for p in backups.detect_places()}
    assert "Dropbox" in names and any(n.startswith("OneDrive") for n in names)
