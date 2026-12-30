# Cloud validation

Linux x86_64, Python 3.12. No FL Studio host, Windows desktop or customer plugins present.
The 104 targeted upstream and SDK tests and 5 companion tests passed. See START-HERE.md for commands.
MCP stdio negotiation, discovery, audio measurement, synthetic MIDI tempo changes, FL command construction, snapshot isolation, stale output, silence and short output rejection covered. FL launch was mocked.
The integration fixture was CHOWTapeModel.vst3 from spotify/pedalboard ef2aa99cfd1f3e8fa7b253756036fdbcf229eec6, tests/plugins/effect/Linux. No plugin binary is redistributed.
Two seconds of 440 Hz sine, amplitude 0.15, 48 kHz mono, tail 0. Input gain 0.45 and 0.85 returned -35.9 and -22.0 LUFS respectively in a sample run. These measurements test that control changes affect audio, not plugin quality.
Raw state alone initially failed to restore input gain. Explicit normalized overrides are now saved alongside the plugin blob and verified after loading. Both settings were recovered in independent processes.
External MIDI scheduling was tested with a tempo change. No real instrument VST3 was available. Live FL edits, PowerShell installation, GitHub publishing, commercial licenses, and FL64 project export require Windows/user-side verification. Offline export makes no guarantee of faster than real time.
