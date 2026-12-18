import os
import socket
import time
from pathlib import Path

import pytest
from nlc.core import friends


def line(text):
    return "[12:30:44] [Render thread/INFO]: " + text


def test_presence_requires_confirmation_and_resets(monkeypatch):
    game = friends.Game("1.21", "Fabric")
    assert not game.feed(line("[CHAT] Connecting to attacker.net, 25565"))
    assert not game.feed("Connecting to attacker.net, 25565")
    assert game.feed(line("Connecting to Play.Example.org, 25565"))
    assert game.activity == "Playing" and not game.address
    assert game.feed(line("Loaded 42 advancements"))
    assert game.address == "play.example.org"
    game.feed(line("Connecting to other.example.org, 25570"))
    assert not game.address
    game.feed(line("Disconnected from server"))
    game.feed(line("Loaded 0 advancements"))
    assert not game.address
    game.feed(line("Connecting to other.example.org, 25570"))
    game.since -= 100
    game.feed(line("Loaded 1 advancements"))
    assert not game.address
    game.feed(line("Starting integrated minecraft server version 1.21"))
    assert game.activity == "Singleplayer"


@pytest.mark.parametrize(
    "host",
    [
        "localhost",
        "127.0.0.1",
        "192.168.5.10:25565",
        "[::1]",
        "169.254.169.254",
        "10.0.0.1",
        "224.1.1.1",
        "[fc00::1]",
        "--demo",
        "invalid host",
    ],
)
def test_reject_nonpublic(host):
    with pytest.raises(ValueError):
        friends.public_address(host)


def test_reject_private_srv_and_mixed_answers(monkeypatch):
    from types import SimpleNamespace

    import dns.resolver

    monkeypatch.setattr(
        dns.resolver, "resolve", lambda *a, **kw: [SimpleNamespace(target="127.0.0.1")]
    )
    with pytest.raises(ValueError):
        friends.public_address("play.example.net")
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *a, **kw: [(0, 0, 0, "", ("8.8.8.8",)), (0, 0, 0, "", ("10.1.2.3",))],
    )
    with pytest.raises(ValueError):
        friends.public_address("play.example.net:25577")


def test_fingerprint_normalizes_default_port():
    assert friends.fingerprint("MC.EXAMPLE.NET:25565") == friends.fingerprint(
        "mc.example.net"
    )
    assert (
        friends.canonical("[2606:4700:4700::1111]:25568")
        == "[2606:4700:4700::1111]:25568"
    )


def test_private_mode_does_not_publish_to_hub(tmp_path, monkeypatch):
    import json
    from types import SimpleNamespace

    client = friends.Friends(tmp_path, lambda *_: None, dict, None, None, None)
    client.connected = True
    sent = []
    client.ws = SimpleNamespace(send=lambda raw: sent.append(json.loads(raw)))
    game = friends.Game("1.21", "Vanilla")
    game.address, game.activity = "play.example.org", "Multiplayer"
    client.games["1"] = game
    client.prefs = {"sharing": "Multiplayer", "status": "Online"}
    client.publish()
    assert "address" not in sent[-1]
    client.prefs["sharing"] = "Share"
    client.streamer = True
    client.publish()
    assert sent[-1]["private"] and "address" not in sent[-1]
    client.streamer = False
    monkeypatch.setattr(friends, "public_address", lambda x: x)
    client.publish()
    assert sent[-1]["address"] == game.address
    assert "address" not in client.path.read_text().split('"snapshot":')[-1]


@pytest.mark.skipif(
    os.getenv("NLC_FRIENDS_TEST") != "1", reason="Requires disposable local Worker"
)
def test_two_launchers(tmp_path, monkeypatch):
    port = int(os.getenv("NLC_FRIENDS_TEST_PORT", "8794"))
    monkeypatch.setenv("NLC_FRIENDS_URL", f"http://127.0.0.1:{port}")
    monkeypatch.setattr(friends, "public_address", lambda a: a)
    launches = []
    errors = []

    def wait(predicate):
        for _ in range(150):
            if predicate():
                return
            time.sleep(0.04)
        pytest.fail("Missing live update " + str(errors))

    def create(name):
        events = []
        creds = {}
        client = friends.Friends(
            Path(tmp_path) / name,
            lambda _, event: (
                errors.append(event["error"])
                if "error" in event
                else events.append(event)
            ),
            lambda: {"installations": [{"id": "test"}]},
            launches.append,
            None,
            None,
        )
        client.store = lambda data=None: (
            creds.update(data) if data is not None else creds
        )
        client.approved = True
        client.credentials(client.request("register", name=name))
        client.connect()
        wait(lambda: client.connected)
        return client, events

    a, events = create("Alex")
    b, other = create("Steve")
    try:
        a.handle({"op": "request", "value": b.snapshot["tag"]})
        wait(lambda: b.snapshot["rows"])
        b.handle({"op": "accept", "id": a.snapshot["id"]})
        wait(lambda: a.snapshot["rows"] and a.snapshot["rows"][0]["kind"] == "friend")
        wait(
            lambda: (
                a.chat
                and b.chat
                and hasattr(a.chat, "device")
                and hasattr(b.chat, "device")
            )
        )
        a.submit({"op": "chat_open", "id": b.snapshot["id"]})
        b.submit({"op": "chat_open", "id": a.snapshot["id"]})
        a.submit(
            {"op": "chat_text", "id": b.snapshot["id"], "value": "hello encrypted"}
        )
        wait(
            lambda: any(
                any(
                    m["text"] == "hello encrypted" and m["status"] == "delivered"
                    for m in e.get("chat", {}).get("rows", [])
                )
                for e in events
            )
        )
        b.submit({"op": "chat_text", "id": a.snapshot["id"], "value": "reply"})
        wait(
            lambda: any(
                any(m["text"] == "reply" for m in e.get("chat", {}).get("rows", []))
                for e in events
            )
        )
        from PIL import Image

        pic = tmp_path / "preview.png"
        Image.new("RGB", (200, 100), "red").save(pic)
        a.submit({"op": "chat_preview", "id": b.snapshot["id"], "value": str(pic)})
        wait(lambda: any(e.get("preview") for e in events))
        a.submit({"op": "chat_image", "id": b.snapshot["id"]})
        wait(
            lambda: any(
                any(m["kind"] == "image" for m in e.get("chat", {}).get("rows", []))
                for e in other
            )
        )
        mid = next(
            m["id"]
            for e in other
            for m in e.get("chat", {}).get("rows", [])
            if m["kind"] == "image"
        )
        b.submit({"op": "chat_download", "id": a.snapshot["id"], "server": mid})
        wait(
            lambda: any(
                any(m.get("thumb") for m in e.get("chat", {}).get("rows", []))
                for e in other
            )
        )
        b.submit(
            {
                "op": "chat_report",
                "id": a.snapshot["id"],
                "server": mid,
                "value": "Selected screenshot",
            }
        )
        wait(lambda: any(e.get("evidence") for e in other))
        report = tmp_path / "review.eml"
        b.submit({"op": "chat_draft", "id": a.snapshot["id"], "value": str(report)})
        wait(lambda: any(e.get("evidence") == "" for e in other))
        from email.parser import BytesParser
        from email.policy import default

        draft = BytesParser(policy=default).parsebytes(report.read_bytes())
        assert draft["To"] == "amdev+report@email.com"
        assert len(list(draft.iter_attachments())) == 1
        assert "hello encrypted" not in draft.get_body().get_content()
        assert b"hello encrypted" not in b.chat.v.path.read_bytes()
        b.handle({"op": "prefs", "id": "sharing", "value": "Share"})
        wait(lambda: b.prefs["sharing"] == "Share")
        b.game("s", "start", version="1.21", loader="Vanilla")
        b.game("s", "log", line("Connecting to play.example.net, 25565"))
        b.game("s", "log", line("Loaded 100 advancements"))
        wait(lambda: any(e.get("presence", {}).get("joinable") for e in events))
        a.handle({"op": "join", "id": b.snapshot["id"]})
        a.handle({"op": "launch", "id": b.snapshot["id"], "value": "test"})
        assert launches == [
            {"installation_id": "test", "friend_address": "play.example.net"}
        ]
        b.handle({"op": "prefs", "id": "paused", "value": "true"})
        with pytest.raises(ValueError):
            a.handle({"op": "join", "id": b.snapshot["id"]})
    finally:
        for client in (a, b):
            client.enabled = False
            client.request("delete")


def test_social_profile_consent(tmp_path, monkeypatch):
    from nlc.core.social import POLICY, Social

    events = []
    profiles = {
        "profiles": [
            {"type": "microsoft", "uuid": "a"},
            {"type": "ely.by", "uuid": "b"},
        ],
        "active_profile_index": 0,
    }
    router = Social(
        tmp_path, lambda _, e: events.append(e), lambda: profiles, None, None, None
    )
    monkeypatch.setattr(friends.Friends, "submit", lambda self, b: None)
    router.activate()
    assert router.current is None
    with pytest.raises(ValueError):
        router.submit({"op": "consent", "save": True, "value": "expired"})
    router.submit({"op": "consent", "save": True, "value": POLICY})
    assert events[-1]["social"]["provider"] == "Microsoft"
    router.data["accounts"] = {"one": "Alex#0001", "two": "Steve#0002"}
    router.choose("one")
    first = router.current
    profiles["active_profile_index"] = 1
    router.activate()
    assert first.retired and events[-1]["social"]["provider"] == "Ely.by"
    router.choose("two")
    assert first.path != router.current.path
    profiles["active_profile_index"] = 0
    router.activate()
    assert first.path == router.current.path
    assert router.data["choices"][router.profile]["id"] == "one"


def test_encrypted_attachment_binding():
    from cryptography.exceptions import InvalidTag
    from nlc.core.chat_store import seal, unseal

    key = os.urandom(32)
    data = seal(key, b"private", "first")
    assert unseal(key, data, "first") == b"private"
    with pytest.raises(InvalidTag):
        unseal(key, data, "second")


def test_legacy_identity_migrates_after_consent(tmp_path, monkeypatch):
    from nlc.core.social import POLICY, Social

    registry = {}

    def store(client, data=None):
        if data is not None:
            registry[client.keyring_account] = data.copy()
        return registry.get(client.keyring_account, {}).copy()

    monkeypatch.setattr(friends.Friends, "store", store)
    old = friends.Friends(tmp_path, None, dict, None, None, None)
    old.store({"refresh": "legacy"})
    old.snapshot = {"id": "legacy-id", "tag": "Alex#1234", "rows": []}
    old.persist()
    social = Social(tmp_path, lambda *_: None, dict, None, None, None)
    social.activate()
    assert old.path.exists() and not social.index.exists()
    social.submit({"op": "consent", "save": True, "value": POLICY})
    moved = social.new("legacy-id")
    assert moved.store() == {"uid": "legacy-id", "refresh": "legacy"}
    assert moved.snapshot["tag"] == "Alex#1234"
    assert not old.path.exists() and not old.store()
    assert "refresh" not in social.index.read_text()


def test_chat_compression_legacy_and_bounds():
    import zlib

    from nlc.core.chat_store import read_wire, wire_bytes

    event = {"kind": "text", "text": "a" * 4000}
    plain = wire_bytes([], event, False)
    compact = wire_bytes([], event, True)
    assert compact.startswith(b"Z1") and len(compact) < len(plain)
    assert read_wire(plain) == read_wire(compact) == [[], event]
    for raw in [
        compact[:-1],
        compact + b"trailing",
        b"Z1" + zlib.compress(b"a" * 32769),
    ]:
        with pytest.raises(ValueError):
            read_wire(raw)


def test_chat_compressed_dimensions():
    import io

    from nlc.core.chat import MAX, image_bytes
    from PIL import Image

    for size, expected in [
        ((2400, 1200), (1920, 960)),
        ((1200, 2400), (960, 1920)),
        ((120, 60), (120, 60)),
    ]:
        buf = io.BytesIO()
        Image.new("RGB", size, "blue").save(buf, "PNG")
        encoded = image_bytes(buf.getvalue())
        with Image.open(io.BytesIO(encoded)) as img:
            assert img.format == "WEBP" and img.size == expected and not img.getexif()
    with pytest.raises(ValueError):
        image_bytes(bytes(MAX + 1))


def test_clipboard_image_stays_a_draft_until_sent(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from PIL import Image, ImageGrab
    from nlc.core.chat import Chat

    monkeypatch.setattr(ImageGrab, "grabclipboard", lambda: Image.new("RGB", (120, 80)))
    events, requests = [], []

    def request(action):
        requests.append(action)
        return {"remaining": 100_000_000}

    client = SimpleNamespace(
        store=lambda data=None: {"uid": "me"},
        path=tmp_path / "friends.json",
        ws=None,
        snapshot={"rows": [{"kind": "friend", "id": "peer", "tag": "Alex"}]},
        send=lambda **kw: events.append(kw),
        request=request,
    )
    chat = Chat(client)
    try:
        chat.handle({"op": "chat_preview", "id": "peer", "value": "clipboard"})
        assert chat.draft[0] == "peer" and chat.draft[1]
        assert events[-1]["preview"]
        assert requests == ["chat_budget"]
        assert chat.db.execute("SELECT COUNT(*) FROM messages").fetchone() == (0,)
    finally:
        chat.db.close()


def test_chat_unavailable_without_losing_local_images(tmp_path):
    import json
    import uuid
    from types import SimpleNamespace

    from nlc.core.chat import Chat

    creds = {"uid": "me"}
    client = SimpleNamespace(
        store=lambda data=None: creds,
        path=tmp_path / "friends.json",
        ws=None,
        snapshot={"rows": [{"kind": "friend", "id": "peer", "tag": "Alex"}]},
        send=lambda **kw: None,
    )
    chat = Chat(client)
    try:
        for local in [True, False]:
            mid = str(uuid.uuid4())
            with chat.db:
                chat.db.execute("INSERT INTO seen VALUES(?)", (mid,))
                chat.db.execute(
                    "INSERT INTO messages VALUES(?,?,?,?,?,?,?,?)",
                    (
                        mid,
                        "peer",
                        "peer",
                        123,
                        "image",
                        '{"text":"Screenshot"}',
                        "received",
                        0,
                    ),
                )
                if local:
                    chat.db.execute(
                        "INSERT INTO media VALUES(?,?,?)", (mid, b"stored", b"preview")
                    )
            chat.receive(
                {"missing": {"src": "peer", "mid": mid, "stamp": 123, "kind": "image"}}
            )
            kind, body = chat.db.execute(
                "SELECT kind,body FROM messages WHERE mid=?", (mid,)
            ).fetchone()
            assert kind == ("image" if local else "unavailable")
            if not local:
                assert (
                    json.loads(body)["text"]
                    == "This image is no longer available. Ask the player to send it again."
                )
        notice = {
            "missing": {
                "src": "peer",
                "mid": str(uuid.uuid4()),
                "stamp": 124,
                "kind": "text",
            }
        }
        chat.receive(notice)
        chat.receive(notice)
        assert (
            chat.db.execute(
                "SELECT count(*) FROM messages WHERE stamp=124 AND kind='unavailable'"
            ).fetchone()[0]
            == 1
        )
    finally:
        chat.close()


def test_auto_away_only_in_launcher(tmp_path):
    import json
    from types import SimpleNamespace

    client = friends.Friends(tmp_path, lambda *_: None, dict, None, None, None)
    client.connected = client.idle = True
    sent = []
    client.ws = SimpleNamespace(send=lambda raw: sent.append(json.loads(raw)))
    client.prefs = {"autoAway": True}
    client.publish()
    assert sent[-1]["idle"]
    client.games["1"] = friends.Game("1.21", "Vanilla")
    client.publish()
    assert "idle" not in sent[-1]
    client.games.clear()
    client.prefs["autoAway"] = False
    client.publish()
    assert "idle" not in sent[-1]


def test_profile_identity_change_limit_survives_restart(tmp_path, monkeypatch):
    from nlc.core import social

    events = []
    profiles = {"profiles": [{"uuid": "a"}, {"uuid": "b"}], "active_profile_index": 0}
    now = [1000]
    monkeypatch.setattr(social.time, "time", lambda: now[0])
    monkeypatch.setattr(friends.Friends, "submit", lambda *_: None)

    def make():
        return social.Social(
            tmp_path, lambda _, e: events.append(e), lambda: profiles, None, None, None
        )

    router = make()
    router.data.update(
        policy=social.POLICY, accounts={"first": "First#1234", "shared": "Next#0001"}
    )
    router.activate()
    router.choose("first")
    router.choose("shared")
    router.submit({"op": "choose", "id": "first", "save": False})
    assert "seven days" in events[-1]["error"]
    assert router.data["choices"][router.profile]["id"] == "shared"
    profiles["active_profile_index"] = 1
    router.activate()
    router.choose("shared")
    assert len(router.data["choices"]) == 2
    profiles["active_profile_index"] = 0
    router = make()
    router.activate()
    now[0] += 604799
    router.choose("first")
    assert "seven days" in events[-1]["error"]
    now[0] += 1
    router.choose("first")
    assert router.data["choices"][router.profile]["id"] == "first"
    router.choose("shared")
    assert "seven days" in events[-1]["error"]


def test_keyring_account_matches_existing_cache(tmp_path, monkeypatch):
    import hashlib
    import json

    origin = "https://friends.example.org"
    monkeypatch.setenv("NLC_FRIENDS_URL", origin + "/")
    path = tmp_path / "friends.json"
    legacy = hashlib.sha256((str(path.resolve()) + origin).encode()).hexdigest()
    path.write_text(json.dumps({"key": legacy, "known": {"id": "Alex"}}))
    client = friends.Friends(tmp_path, None, dict, None, None, None)
    assert client.keyring_account == legacy
    assert client.enabled and client.known == {"id": "Alex"}


@pytest.mark.parametrize("origin", [
    "https://user:pass@example.org", "https://example.org/?token=value",
    "https://example.org/path", "https://example.org#fragment", "http://example.org",
    "https://example.org:invalid", "https://example.org:0", "https://bad host",
])
def test_friends_rejects_non_public_origins(monkeypatch, origin):
    monkeypatch.setenv("NLC_FRIENDS_URL", origin)
    assert friends._service_origin() == ""
