import shutil
from dataclasses import replace
from pathlib import Path, PureWindowsPath

import pytest
from filelock import Timeout

from tum_mcp import browser_profiles as profiles
from tum_mcp import profile_paths
from tum_mcp.moodle.browsers import BrowserChoice, BrowserSetupError, WindowsHost


def test_saved_profile_management_remembers_the_exact_profile(
    tmp_path: Path,
) -> None:
    chrome = BrowserChoice("Chrome", "chrome")
    edge = BrowserChoice("Edge", "edge")
    other = profiles.create_profile(chrome, "Work")
    saved = profiles.create_profile(chrome, "Study")
    profiles.remember_browser(saved)
    assert profiles.browser_choices((chrome, edge))[0] == saved
    assert len(profiles.read_preferences().profiles) == 2
    profiles.rename_profile(saved, "University")
    assert profiles.browser_choices((chrome, edge))[0].profile.name == "University"
    assert profiles.browser_choices((chrome, edge))[0].login_label == "Chrome (University)"
    profiles.remove_profile(saved)
    assert not Path(saved.profile.root).exists()
    assert Path(other.profile.root).is_dir()
    assert profiles.browser_choices((chrome, edge))[0] == chrome
    profiles.remember_browser(edge)
    assert profiles.browser_choices((chrome, edge))[0] == edge
    assert profiles.browser_choices((chrome,)) == (chrome, other)


def test_missing_profile_falls_back_and_in_use_profiles_cannot_be_removed(
    tmp_path: Path,
) -> None:
    browser = BrowserChoice("Chrome", "chrome")
    saved = profiles.create_profile(browser, "Study")
    root = Path(saved.profile.root)
    profiles.remember_browser(saved)
    assert profiles.browser_choices((browser,))[0] == saved
    with profiles.profile_lock(saved), pytest.raises(Timeout):
        profiles.remove_profile(saved)
    assert root.is_dir()
    profiles.remove_profile(saved)
    assert not root.exists() and profiles.read_preferences().profiles == ()
    saved = profiles.create_profile(browser, "Missing")
    profiles.remember_browser(saved)
    shutil.rmtree(saved.profile.root)
    assert profiles.browser_choices((browser,)) == (browser,)


@pytest.mark.parametrize("platform", ["darwin", "win32", "linux", "wsl1", "wsl2"])
def test_profiles_use_the_browser_host_paths(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    platform: str,
) -> None:
    windows = platform.startswith("wsl")
    browser = BrowserChoice("Chrome", "D:\\Apps\\chrome.exe" if windows else "chrome", windows)
    monkeypatch.setattr(profile_paths.sys, "platform", "linux" if windows else platform)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "home"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "roaming"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.delenv("CHROME_CONFIG_HOME", raising=False)
    monkeypatch.delenv("CHROME_USER_DATA_DIR", raising=False)
    host = WindowsHost(
        PureWindowsPath("D:/Users/Synthetic"), PureWindowsPath("D:/Local"), (), "x64"
    )
    monkeypatch.setattr(profile_paths, "windows_host", lambda: host)

    def translate(path: str, *, windows: bool = False) -> str:
        if windows:
            return str(PureWindowsPath("D:/") / Path(path).relative_to(tmp_path).as_posix())
        return str(tmp_path / PureWindowsPath(path).relative_to("D:/").as_posix())

    monkeypatch.setattr(profile_paths, "wsl_path", translate)
    if windows:
        assert profile_paths.managed_root(browser).is_relative_to(
            tmp_path / "Local/TUMMCP/browser-profiles"
        )
        assert (
            profile_paths.launch_path(browser, tmp_path / "Local/Profile") == "D:\\Local\\Profile"
        )
        assert profile_paths.local_path(browser, "D:\\Local\\Profile") == tmp_path / "Local/Profile"
    else:
        from tum_mcp.settings import data_path

        assert profile_paths.managed_root(browser).is_relative_to(data_path() / "browser-profiles")


def test_login_setup_creates_the_selected_browser_profile(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tum_mcp.commands import browser_profiles as command
    from tum_mcp.commands import choices, terminal_input

    browsers = (BrowserChoice("Chrome", "chrome"), BrowserChoice("Edge", "edge"))
    answers = iter(("4", "2", ""))
    monkeypatch.setenv("TERM", "dumb")
    for module in (command, choices, terminal_input):
        monkeypatch.setattr(module, "numbered_input", lambda prompt: next(answers))
    selected = command.choose_login_browser(browsers)
    assert selected.executable == "edge"
    assert Path(selected.profile.root).is_dir()
    assert profiles.browser_choices(browsers)[0] == selected


def test_login_recommends_a_saved_profile_and_labels_one_time_windows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tum_mcp.commands import browser_profiles as command

    chrome, edge = BrowserChoice("Chrome", "chrome"), BrowserChoice("Edge", "edge")
    menus: list[list[str]] = []

    def login(label: str) -> BrowserChoice:
        def choose(title: str, entries: tuple[tuple[object, str], ...]) -> object:
            menus.append([text for _, text in entries])
            return next(value for value, text in entries if text == label)

        monkeypatch.setattr(command, "choose", choose)
        return command.choose_login_browser((chrome, edge))

    setup = "Set up a saved profile…"
    # Without saved profiles, the first entry creates one named TUM.
    created = login("Chrome - saved profile (recommended)")
    assert menus[-1] == [
        "Chrome - saved profile (recommended)",
        "Chrome (one-time)",
        "Edge (one-time)",
        setup,
    ]
    assert created.profile is not None and created.profile.name == "TUM"
    # The remembered saved profile stays first.
    assert login("Edge (one-time)") == edge
    assert menus[-1] == ["Chrome (TUM)", "Chrome (one-time)", "Edge (one-time)", setup]
    # After a one-time window, that browser's saved profile is recommended first ...
    assert login("Chrome (one-time)") == chrome
    assert menus[-1] == [
        "Edge - saved profile (recommended)",
        "Chrome (TUM)",
        "Edge (one-time)",
        "Chrome (one-time)",
        setup,
    ]
    # ... or its existing one is offered first instead of a duplicate.
    assert login("Chrome (TUM)") == created
    assert menus[-1] == ["Chrome (TUM)", "Chrome (one-time)", "Edge (one-time)", setup]
    assert len(profiles.read_preferences().profiles) == 1


def test_login_recommends_the_last_browser_when_its_saved_profile_is_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tum_mcp.commands import browser_profiles as command

    chrome, edge = BrowserChoice("Chrome", "chrome"), BrowserChoice("Edge", "edge")
    saved = profiles.create_profile(edge, "Study")
    profiles.remember_browser(saved)
    shutil.rmtree(saved.profile.root)
    menus: list[list[str]] = []

    def choose(title: str, entries: tuple[tuple[object, str], ...]) -> object:
        menus.append([text for _, text in entries])
        return entries[0][0]

    monkeypatch.setattr(command, "choose", choose)
    selected = command.choose_login_browser((chrome, edge))
    assert menus[0][:3] == [
        "Edge - saved profile (recommended)",
        "Edge (one-time)",
        "Chrome (one-time)",
    ]
    assert selected.executable == "edge" and selected.profile is not None


def test_damaged_profile_session_is_reported_without_overwriting_it() -> None:
    from unittest.mock import MagicMock

    from tum_mcp.moodle.secret_files import local_cipher
    from tum_mcp.profile_cookies import cookie_file
    from tum_mcp.profile_session import login_context

    saved = profiles.create_profile(BrowserChoice("Chrome", "chrome"), "Study")
    path = cookie_file(saved.profile)
    local_cipher(path.parent, create=True)
    path.write_bytes(b"damaged-synthetic-session")
    with pytest.raises(BrowserSetupError, match="unreadable"):
        with login_context(MagicMock(), saved, headless=True):
            pytest.fail("Unreadable sessions must fail before login proceeds.")
    assert path.read_bytes() == b"damaged-synthetic-session"


def test_profile_ownership_cannot_be_redirected_to_an_external_directory(tmp_path: Path) -> None:
    browser = BrowserChoice("Chrome", "chrome")
    root = tmp_path / "external"
    root.mkdir()
    (root / "keep.txt").write_text("unrelated data", encoding="utf-8")
    saved = profiles.create_profile(browser, "Study")
    profile = saved.profile.model_copy(update={"root": str(root)})
    with pytest.raises(BrowserSetupError, match="ownership"):
        profiles.remove_profile(replace(browser, profile=profile))
    assert (root / "keep.txt").read_text(encoding="utf-8") == "unrelated data"


@pytest.mark.parametrize(
    "windows_path", [r"D:\Profiles\Synthetic User", r"\\synthetic-host\profiles\Study"]
)
def test_wsl_persistent_profile_path_survives_python_and_windows_node_normalization(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    windows_path: str,
) -> None:
    import os
    import subprocess
    from unittest.mock import AsyncMock

    import playwright
    from playwright.sync_api import Error, sync_playwright

    from tum_mcp import profile_session

    profile = profiles.BrowserProfile(
        id="a" * 32, executable="unused", root=windows_path, name="Synthetic"
    )
    browser = BrowserChoice("Windows browser", "unused", True, profile)
    root = tmp_path / profile.id
    root.mkdir()
    monkeypatch.setattr(profile_paths, "managed_root", lambda _: tmp_path)
    monkeypatch.setattr(profile_paths, "local_path", lambda *_: root)
    monkeypatch.setattr(profile_session, "protect_directory", lambda *_: None)
    probe = AsyncMock(side_effect=Error("Synthetic protocol capture; no browser is launched."))
    with sync_playwright() as driver:
        monkeypatch.setattr(driver.chromium._impl_obj._channel, "send_return_as_dict", probe)
        with pytest.raises(BrowserSetupError):
            with profile_session.login_context(driver.chromium, browser, headless=True):
                pytest.fail("The synthetic protocol capture must stop before launch.")
    transmitted = probe.call_args.args[2]["userDataDir"]
    node = Path(playwright.__file__).parent / "driver" / ("node.exe" if os.name == "nt" else "node")
    result = subprocess.run(  # noqa: S603
        [
            str(node),
            "--eval",
            "process.stdout.write(require('node:path').win32.resolve(process.argv[1]))",
            transmitted,
        ],
        capture_output=True,
        text=True,
        check=True,
        timeout=10,
    )
    resolved = result.stdout.replace("\\\\?\\UNC\\", "\\\\", 1).removeprefix("\\\\?\\")
    assert PureWindowsPath(resolved) == PureWindowsPath(windows_path)


def test_profile_root_rejects_symlinked_managed_root_ancestor(tmp_path: Path) -> None:
    browser = BrowserChoice("Chrome", "chrome")
    saved = profiles.create_profile(browser, "Study")
    managed = profile_paths.managed_root(browser)
    external = tmp_path / "external-profiles"
    external.mkdir()
    shutil.move(str(managed), str(external / managed.name))
    try:
        managed.symlink_to(external / managed.name, target_is_directory=True)
    except OSError:
        pytest.skip("This profile cannot create symlinks.")
    with pytest.raises(BrowserSetupError, match="ownership"):
        profile_paths.profile_root(saved)


def _create_login_db(path: Path, rows: list[tuple[str, bytes]]) -> None:
    import sqlite3

    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute(
            "CREATE TABLE logins ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "origin_url VARCHAR NOT NULL, "
            "password_value BLOB, "
            "blacklisted_by_user INTEGER NOT NULL DEFAULT 0)"
        )
        connection.execute(
            "CREATE TABLE insecure_credentials ("
            "parent_id INTEGER REFERENCES logins(id) ON DELETE CASCADE, "
            "insecurity_type INTEGER NOT NULL)"
        )
        connection.execute(
            "CREATE TABLE password_notes ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "parent_id INTEGER NOT NULL REFERENCES logins(id) ON DELETE CASCADE, "
            "value BLOB)"
        )
        connection.execute(
            "CREATE TABLE sync_entities_metadata ("
            "storage_key INTEGER PRIMARY KEY AUTOINCREMENT, "
            "metadata VARCHAR NOT NULL)"
        )
        for origin, blob in rows:
            cursor = connection.execute(
                "INSERT INTO logins (origin_url, password_value, blacklisted_by_user) "
                "VALUES (?, ?, ?)",
                (origin, blob, 1 if blob == b"" else 0),
            )
            login_id = cursor.lastrowid
            connection.execute(
                "INSERT INTO insecure_credentials (parent_id, insecurity_type) VALUES (?, 0)",
                (login_id,),
            )
            connection.execute(
                "INSERT INTO password_notes (parent_id, value) VALUES (?, ?)",
                (login_id, blob),
            )
            connection.execute(
                "INSERT INTO sync_entities_metadata (storage_key, metadata) VALUES (?, 'meta')",
                (login_id,),
            )


def _create_cookie_db(path: Path, prefixes: list[bytes]) -> None:
    import sqlite3

    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as connection:
        connection.execute("CREATE TABLE cookies (encrypted_value BLOB)")
        for prefix in prefixes:
            connection.execute(
                "INSERT INTO cookies (encrypted_value) VALUES (?)", (prefix + b"xx",)
            )


def test_repair_macos_login_stores_preserves_v10_only_profiles(tmp_path: Path) -> None:
    import sqlite3

    from tum_mcp.profile_session import repair_macos_login_stores

    profile_dir = tmp_path / "Profile #1" / "Default"
    login_db = profile_dir / "Login Data"
    _create_login_db(login_db, [("https://login.tum.de/", b"v10" + b"a" * 32)])
    _create_cookie_db(profile_dir / "Cookies", [b"v10"])
    assert not repair_macos_login_stores(profile_dir)
    with sqlite3.connect(login_db) as connection:
        assert connection.execute("SELECT count(*) FROM logins").fetchone()[0] == 1


def test_repair_macos_login_stores_prunes_v10_rows_when_v11_is_active(tmp_path: Path) -> None:
    import sqlite3

    from tum_mcp.profile_session import repair_macos_login_stores

    # Mixed v10 + v11 + declined-site row: only v10 rows and their dependent rows are removed.
    profile_dir = tmp_path / "Profile #2" / "Default"
    login_db = profile_dir / "Login Data"
    _create_login_db(
        login_db,
        [
            ("https://campus.tum.de/", b"v10" + b"a" * 32),
            ("https://login.tum.de/", b"v11" + b"b" * 32),
            ("https://never.invalid/", b""),
        ],
    )
    assert repair_macos_login_stores(profile_dir)
    with sqlite3.connect(login_db) as connection:
        origins = [
            row[0] for row in connection.execute("SELECT origin_url FROM logins ORDER BY id")
        ]
        assert origins == ["https://login.tum.de/", "https://never.invalid/"]
        assert connection.execute("SELECT count(*) FROM insecure_credentials").fetchone()[0] == 2
        assert connection.execute("SELECT count(*) FROM password_notes").fetchone()[0] == 2
        assert connection.execute("SELECT count(*) FROM sync_entities_metadata").fetchone()[0] == 2

    # Second run is a clean no-op.
    assert not repair_macos_login_stores(profile_dir)

    # A profile with only legacy v10 passwords but v11 cookies is also repaired.
    cookie_only_dir = tmp_path / "Profile #3" / "Default"
    cookie_login_db = cookie_only_dir / "Login Data"
    _create_login_db(cookie_login_db, [("https://campus.tum.de/", b"v10" + b"a" * 32)])
    _create_cookie_db(cookie_only_dir / "Cookies", [b"v11"])
    assert repair_macos_login_stores(cookie_only_dir)
    with sqlite3.connect(cookie_login_db) as connection:
        assert connection.execute("SELECT count(*) FROM logins").fetchone()[0] == 0


def test_repair_macos_login_stores_ignores_symlinks(tmp_path: Path) -> None:
    import sqlite3

    from tum_mcp.profile_session import repair_macos_login_stores

    profile_dir = tmp_path / "Default"
    profile_dir.mkdir()
    external = tmp_path / "external-login-data"
    _create_login_db(
        external,
        [
            ("https://campus.tum.de/", b"v10" + b"a" * 32),
            ("https://login.tum.de/", b"v11" + b"b" * 32),
        ],
    )
    try:
        (profile_dir / "Login Data").symlink_to(external)
    except OSError:
        pytest.skip("This profile cannot create symlinks.")
    assert not repair_macos_login_stores(profile_dir)
    with sqlite3.connect(external) as connection:
        assert connection.execute("SELECT count(*) FROM logins").fetchone()[0] == 2


def test_login_context_repairs_macos_login_stores_before_launch_and_after_close(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from unittest.mock import MagicMock

    from tum_mcp import profile_session

    saved = profiles.create_profile(BrowserChoice("Chrome", "chrome"), "Study")
    events: list[str] = []
    engine = MagicMock()
    context = engine.launch_persistent_context.return_value
    context.browser.is_connected.return_value = False
    engine.launch_persistent_context.side_effect = lambda **_: events.append("launch") or context
    context.close.side_effect = lambda: events.append("close")
    monkeypatch.setattr(profile_session.sys, "platform", "darwin")
    monkeypatch.setattr(
        profile_session,
        "repair_macos_login_stores",
        lambda path: events.append(f"repair:{path.name}") or False,
    )
    with profile_session.login_context(engine, saved, headless=True):
        events.append("body")
    assert events == ["repair:Default", "launch", "body", "close", "repair:Default"]
