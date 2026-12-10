"""The shell (`fo-screen`): picks the screen, hosts the apps, handles taps.

Always-working parts are here: top bar, nav, lock while busy, safety screens,
Menu, double-tap confirm, and sending actions to the core. Apps (Photos,
History, Alerts, System, Settings, ...) are loaded from folders with an
`app.toml` and run guarded: an app that fails closes, raises an amber alert and
is disabled after 3 failures in 10 minutes. Apps draw only inside the two panes;
the shell draws the top bar and nav over them afterwards.
"""

import importlib.util
import json
import os
import time
import traceback

try:
    import tomllib
except ImportError:  # Python < 3.11
    tomllib = None

from . import kit, screens
from .kit import RX0, RX1, Canvas
from .model import clock as real_clock
from .model import session_files

KIT_VERSION = 1
ARM_SECONDS = 3.0
APP_FAILURES = 3
APP_WINDOW = 600

__version__ = "2.0"


class AppSlot:
    def __init__(self, folder, manifest, error=None):
        self.folder = folder
        self.m = manifest or {}
        self.name = self.m.get("name") or os.path.basename(folder)
        self.title = self.m.get("title") or self.name.title()
        self.icon = self.m.get("icon") or "info"
        self.version = self.m.get("version", "?")
        self.menu = self.m.get("menu", True)
        self.error = error          # load or manifest error: greyed in Menu
        self.instance = None
        self.failures = []
        self.disabled = None        # reason, after too many failures

    @property
    def usable(self):
        return not self.error and not self.disabled


def load_manifests(apps_dir, disabled=()):
    slots = {}
    try:
        names = sorted(os.listdir(apps_dir))
    except OSError:
        return slots
    for n in names:
        folder = os.path.join(apps_dir, n)
        mf = os.path.join(folder, "app.toml")
        if not os.path.isfile(mf):
            continue
        err, m = None, {}
        try:
            with open(mf, "rb") as f:
                m = tomllib.load(f) if tomllib else {}
            if m.get("kit", KIT_VERSION) > KIT_VERSION:
                err = f"needs kit {m.get('kit')}"
        except (OSError, ValueError) as e:
            err = f"bad app.toml: {e}"
        slot = AppSlot(folder, m, err)
        if slot.name in disabled:
            slot.disabled = "disabled with ogbpi-app"
        slots[slot.name] = slot
    return slots


class Api:
    """What an app gets from the shell."""

    def __init__(self, shell, slot):
        self.shell = shell
        self.slot = slot
        self.data_dir = os.path.join(shell.data_dir, "apps", slot.name)

    @property
    def status(self):
        return self.shell.status or {}

    def call(self, cmd, **args):
        return self.shell.gate.call(cmd, **args)

    def thumb(self, abs_path, kind="grid"):
        return self.shell.thumb(abs_path, kind)

    def owner_of(self, session):
        return self.shell.owner_of(session)

    def open(self, name, **kw):
        self.shell.open_app(name, **kw)

    def home(self):
        self.shell.go_home()

    def alert(self, text, level="amber"):
        self.shell.local_alert(text, level)

    @property
    def local_alerts(self):
        return self.shell.local_alerts

    def dismiss_local(self, i):
        if 0 <= i < len(self.shell.local_alerts):
            self.shell.local_alerts.pop(i)

    @property
    def apps(self):
        return self.shell.apps

    def armed(self, key):
        return self.shell.armed == key


class Ctx:
    """Per-frame view of everything a screen needs."""

    def __init__(self, shell):
        self.status = shell.status or {}
        self.armed = shell.armed
        self.local_alerts = shell.local_alerts
        self.clock = shell.clock
        self.session_thumbs = shell.session_thumbs
        self.owner_of = shell.owner_of
        self.app_status_lines = shell.app_status_lines


class Shell:
    def __init__(self, gate, thumbs=None, apps_dir=None, data_dir="/tmp", clock=None, log=None):
        self.gate = gate
        self.thumbs = thumbs
        self.data_dir = data_dir
        self.clock = clock or real_clock
        self.log = log or (lambda *a: None)
        self.status = None
        self.view = None                 # None = live, else app name
        self.armed = None
        self.armed_at = 0.0
        self.verdict_seen = 0
        self.local_alerts = []
        self.shutting = None             # None, or the core's reply to shutdown
        self.canvas = None
        self._owners = {}
        self._seen = None
        disabled = self._disabled_list()
        self.apps = load_manifests(apps_dir, disabled) if apps_dir else {}

    def _disabled_list(self):
        try:
            with open(os.path.join(self.data_dir, "apps-disabled.json")) as f:
                return set(json.load(f))
        except (OSError, ValueError):
            return set()

    # ---- status ------------------------------------------------------------------

    def update(self, status):
        """New status.json. Events (question, card in, run finished) bring the live view back."""
        self.status = status
        if not status:
            return
        qs = tuple(q["id"] for q in status.get("questions") or [])
        run = status.get("run")
        run_key = (run or {}).get("dev"), (run or {}).get("started")
        last_at = ((status.get("last") or [{}])[0]).get("finished_at")
        waiting = tuple(c["dev"] for c in status.get("cards") or [] if c.get("state") == "waiting_for_vault")
        seen = (qs, run_key, last_at, waiting)
        if self._seen is not None and seen != self._seen:
            # Something new happened: show it (a question, a card, a run, a result).
            if qs or run or last_at != self._seen[2] or (waiting and waiting != self._seen[3]):
                self.view = None
        self._seen = seen
        if self.locked():
            self.view = None

    def locked(self):
        return bool(self.status and self.status.get("run"))

    # ---- helpers for screens -------------------------------------------------------

    def vault_path(self):
        v = (self.status or {}).get("vault")
        return v.get("path") if v else None

    def vault_id(self):
        v = (self.status or {}).get("vault")
        return v.get("vault_id") if v else None

    def thumb(self, abs_path, kind="grid"):
        if not self.thumbs:
            return None
        return self.thumbs.get(self.vault_id(), abs_path, kind)

    def session_thumbs(self, session, n):
        vp = self.vault_path()
        if not vp or not session or not self.thumbs:
            return []
        out = []
        for name in session_files(vp, session)[:n * 2]:
            im = self.thumb(os.path.join(vp, session, name))
            if im is not None:
                out.append(im)
            if len(out) >= n:
                break
        return out

    def owner_of(self, session):
        """Latest owner of a session (owner.jsonl on the vault), or None."""
        vp = self.vault_path()
        if not vp or not session:
            return None
        p = os.path.join(vp, session, ".offload", "owner.jsonl")
        try:
            mt = os.stat(p).st_mtime_ns
        except OSError:
            return self._owners.get(session, (None, None))[1]
        cached = self._owners.get(session)
        if cached and cached[0] == mt:
            return cached[1]
        owner = None
        try:
            with open(p, encoding="utf-8", errors="replace") as f:
                for line in f:
                    try:
                        owner = json.loads(line)["owner"]
                    except (ValueError, KeyError):
                        pass
        except OSError:
            pass
        self._owners[session] = (mt, owner)
        return owner

    def app_status_lines(self):
        lines = []
        for slot in self.apps.values():
            if slot.instance and hasattr(slot.instance, "status_lines") and slot.usable:
                try:
                    lines.extend(slot.instance.status_lines() or [])
                except Exception as e:  # noqa: BLE001 - an app must never break Home
                    self.app_failed(slot, e)
        return lines

    def local_alert(self, text, level="amber", detail=""):
        self.local_alerts.append({"level": level, "text": text, "detail": detail, "at": int(time.time()),
                                  "local": True})
        del self.local_alerts[:-20]

    # ---- apps ------------------------------------------------------------------------

    def open_app(self, name, **kw):
        slot = self.apps.get(name)
        if not slot or not slot.usable:
            return
        if self.locked():
            return
        try:
            if slot.instance is None:
                spec = importlib.util.spec_from_file_location(f"ogbpi_app_{name}", os.path.join(slot.folder, "app.py"))
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                slot.instance = mod.App(Api(self, slot))
            if hasattr(slot.instance, "opened"):
                slot.instance.opened(**kw)
            self.view = name
        except Exception as e:  # noqa: BLE001
            slot.error = f"failed to load: {e}"
            self.app_failed(slot, e)

    def app_failed(self, slot, e):
        self.log("app", slot.name, "".join(traceback.format_exception(e))[-2000:])
        now = time.time()
        slot.failures = [t for t in slot.failures if now - t < APP_WINDOW] + [now]
        msg = f"{slot.title} app failed: {e}"
        if len(slot.failures) >= APP_FAILURES:
            slot.disabled = "failed 3 times in 10 minutes"
            slot.instance = None
            msg += " (disabled until restart)"
        self.local_alert(msg)
        if self.view == slot.name:
            self.view = None

    def go_home(self):
        self.view = None
        last = ((self.status or {}).get("last") or [{}])[0]
        self.verdict_seen = last.get("finished_at") or self.verdict_seen

    # ---- drawing ----------------------------------------------------------------------

    def render(self):
        if self.armed and time.time() - self.armed_at > ARM_SECONDS:
            self.armed = None
        ctx = Ctx(self)
        c = self._render(ctx)
        self.canvas = c
        return c

    def _render(self, ctx):
        st = self.status
        if self.shutting is not None or (st and st.get("stopping")):
            closed = self.shutting.get("vault_closed") if isinstance(self.shutting, dict) else None
            return screens.s15_shutdown(ctx, closed)
        if not st:
            return screens.no_core(ctx)
        qs = st.get("questions") or []
        if qs:
            return screens.s03_question(ctx, qs[0])
        run = st.get("run")
        if run:
            if run.get("kind") == "reverify":
                return screens.s06_reverify(ctx, run)
            if run.get("phase") == "card_done":
                return screens.s05_card_done(ctx, run)
            return screens.s04_copying(ctx, run)
        if self.view == "menu":
            return self.menu(ctx)
        if self.view:
            slot = self.apps.get(self.view)
            if slot and slot.usable and slot.instance:
                try:
                    return self.app_frame(ctx, slot)
                except Exception as e:  # noqa: BLE001 - guarded app
                    self.app_failed(slot, e)
            self.view = None
        last = (st.get("last") or [None])[0]
        if last and (last.get("finished_at") or 0) > self.verdict_seen:
            return screens.verdict(ctx, last)
        waiting = [c for c in st.get("cards") or [] if c.get("state") == "waiting_for_vault"]
        if waiting:
            return screens.s02_insert_vault(ctx, waiting[0])
        return screens.s01_home(ctx)

    def app_frame(self, ctx, slot):
        app = slot.instance
        if getattr(app, "fullscreen", False):
            c = Canvas()
            app.draw(c)
            return c
        c = screens.shell(ctx)
        kit.panes(c)
        app.draw(c)
        # The shell's chrome goes on top: apps can't draw over it.
        c2 = screens.shell(ctx)
        c.img.paste(c2.img.crop((0, 0, c2.img.width, kit.s(kit.TOP))), (0, 0))
        c.taps = [t for t in c.taps if t[1] >= kit.TOP] + c2.taps
        nav_name = "Photos" if slot.name == "photos" else "Menu"
        c.rect(RX0 + 2, kit.NAV_Y0 - 4, RX1, kit.H - 8, "surface", r=12)
        c.taps = [t for t in c.taps if not (t[0] >= RX0 and t[1] >= kit.NAV_Y0 - 4)]
        kit.nav(c, nav_name, armed=ctx.armed)
        return c

    def menu(self, ctx):
        st = ctx.status
        c = screens.shell(ctx)
        kit.panes(c)
        c.text(20, 50, "MENU", 11, "Bold", fill="muted")
        n_alerts = screens.alert_count(ctx)
        card_in = bool(st.get("cards")) and st.get("vault") and not st.get("run")
        flight_on = bool((st.get("flight") or {}).get("on"))
        items = []
        for name in ("photos", "history", "alerts", "system", "settings"):
            slot = self.apps.get(name)
            if slot and slot.menu:
                label = slot.title + (f"  {n_alerts}" if name == "alerts" and n_alerts else "")
                items.append((slot.icon, label, ("open", name), slot.usable))
        items.append(("replay", "Re-verify", ("reverify",), card_in))
        items.append(("flight", "Flight " + ("on" if flight_on else "off"), ("arm", "flight"), True))
        for slot in self.apps.values():
            if slot.menu and slot.name not in ("photos", "history", "alerts", "system", "settings"):
                items.append((slot.icon if slot.icon in kit.I else "info", slot.title, ("open", slot.name), slot.usable))
        for i, (ic, t, action, ok) in enumerate(items[:10]):
            x = 16 + (i % 2) * 138
            y = 66 + (i // 2) * 46
            c.rect(x, y, x + 130, y + 40, "btn" if ok else "surface2", r=10, outline="btn_line" if ok else None)
            c.icon(x + 10, y + 10, ic if ic in kit.I else "info", 18, fill="text" if ok else "muted")
            c.text(x + 36, y + 12, t, 12, "SemiBold", fill="text" if ok else "muted", max_w=90)
            if ok:
                c.tap(x, y, x + 130, y + 40, action)
        if not card_in:
            c.text(20, 290, "Re-verify needs the card in", 10, fill="muted")
        c.text(RX0 + 12, 50, "Apps", 11, "SemiBold", fill="muted")
        y = 68
        for slot in list(self.apps.values())[:7]:
            state = "OK" if slot.usable and slot.instance else ("not loaded" if slot.usable else
                                                                  (slot.disabled or slot.error or ""))
            c.text(RX0 + 12, y, f"{slot.title} {slot.version} · {state}", 10.5,
                   fill="text" if slot.usable else "muted", max_w=RX1 - RX0 - 20)
            y += 18
        c.icon(RX0 + 12, y + 8, "info", 15, fill="muted")
        c.text(RX0 + 32, y + 9, f"About · v{__version__}", 10.5, fill="muted")
        kit.nav(c, "Menu", armed=ctx.armed)
        return c

    # ---- taps ---------------------------------------------------------------------------

    def tap(self, x, y, remote=False):
        """A touch (or mirror tap, `remote`) at screen point x, y. Returns True if something changed."""
        self.remote_tap = remote
        if self.canvas is None:
            return False
        action = self.canvas.hit(x, y)
        if action is None:
            if self.armed:
                self.armed = None
                return True
            return False
        return self.act(action)

    def act(self, action):
        kind = action[0]
        st = self.status or {}
        if kind == "arm":
            key = action[1]
            if self.armed == key and time.time() - self.armed_at <= ARM_SECONDS:
                self.armed = None
                return self.confirmed(key)
            self.armed = key
            self.armed_at = time.time()
            return True
        self.armed = None
        if kind == "nav":
            where = action[1]
            if where == "home":
                self.go_home()
            elif where == "photos":
                self.open_app("photos")
            elif where == "menu" and not self.locked():
                self.view = "menu"
            return True
        if kind == "open":
            self.open_app(action[1])
            return True
        if kind == "answer":
            r = self.gate.call("answer", id=action[1], choice=action[2], confirm=False)
            self.result(r)
            return True
        if kind == "owner":
            session, user = action[1], action[2]
            r = self.gate.call("set-owner", session=session.split("/", 1)[-1], user=user)
            if r.get("ok"):
                self._owners[session] = (None, user)
            self.result(r)
            return True
        if kind == "reverify":
            self.result(self.gate.call("reverify"))
            return True
        if kind == "app" and self.view:
            slot = self.apps.get(self.view)
            if slot and slot.instance:
                try:
                    slot.instance.tap(action[1:])
                except Exception as e:  # noqa: BLE001
                    self.app_failed(slot, e)
            return True
        return False

    def confirmed(self, key):
        st = self.status or {}
        if key == "flight":
            on = bool((st.get("flight") or {}).get("on"))
            if not on and getattr(self, "remote_tap", False):
                # Flight ON turns Wi-Fi off: it would cut this mirror and SSH, and
                # only the rig's own screen or Ethernet could turn it back off.
                self.local_alert("Flight ON only from the rig's screen", "amber",
                                 "From the mirror it would cut Wi-Fi")
                return True
            self.result(self.gate.call("flight", mode="off" if on else "on"))
        elif key == "infield":
            on = bool((st.get("infield") or {}).get("on", True))
            if not on and getattr(self, "remote_tap", False):
                # In field lets the rig power itself off: nobody may be near it to
                # switch it back on. Only from the rig's own screen.
                self.local_alert("In field only from the rig's screen", "amber",
                                 "From the mirror the rig could power off")
                return True
            self.result(self.gate.call("infield", mode="off" if on else "on"))
        elif key == "power":
            if getattr(self, "remote_tap", False):
                # Nobody may be near the rig to switch it back on.
                self.local_alert("Shut down only from the rig's screen", "amber",
                                 "Over SSH: sudo fo-ctl shutdown")
                return True
            r = self.gate.call("shutdown", force=True)
            if r.get("ok"):
                self.shutting = r.get("result") or {}
            self.result(r)
        elif key.startswith("vault:"):
            qid = int(key.split(":", 1)[1])
            self.result(self.gate.call("answer", id=qid, choice="vault", confirm=True))
        return True

    def result(self, reply):
        if not reply.get("ok"):
            self.local_alert(reply.get("error") or "the core refused", "amber")
