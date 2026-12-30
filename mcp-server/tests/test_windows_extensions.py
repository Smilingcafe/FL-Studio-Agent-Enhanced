"""Windows tool discovery tests, no running FL or real plugin files."""
import anyio

from fl_mcp import server, windows_tools


def test_registration_matches_instructions():
    for workspace, enable in ((True, True), (False, True), (False, False)):
        app = server.create_server(workspace_only=workspace, windows_tools=enable)
        names = {item.name for item in anyio.run(app.list_tools)}
        visible = enable and not workspace
        assert names == ({"run", "live_action", "installed_vst3"} if visible else {"run"})
        assert ("live_action" in app.instructions) == visible


def test_listing_checks_metadata_before_returning_plugins(tmp_path, monkeypatch):
    monkeypatch.setattr(windows_tools, "fl_user_data_dir", lambda: tmp_path)
    path = tmp_path / "FL Studio/Presets/Plugin database/Installed/Effects/VST3"
    path.mkdir(parents=True)
    sample = path / "Mock.fst"
    sample.write_bytes(b"placeholder")
    assert windows_tools.installed_vst3() == []
    sample.with_suffix(".nfo").write_bytes(b"Safe")
    assert windows_tools.installed_vst3("mock") == ["Plugin presets/VST3/Effects/Mock.fst"]
    sample.with_suffix(".nfo").write_bytes("Synthesizer V Sharp".encode("utf-16-le"))
    assert windows_tools.installed_vst3() == []
