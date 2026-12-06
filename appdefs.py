"""What DesktopApp's parts share: the platform flags, sizes and timings, the states' names, the style list.

Imported after app.py's start-up work (on Linux, desktop_linux.prepare_environment() comes first: FLAT asks
the window manager)."""

import json
import sys

from applog import log
from webserve import PREVIEWS
from i18n import N_, tr

LINUX = sys.platform.startswith("linux")
if LINUX:
    import desktop_linux   # no Qt at import


# Transparent room around the pet's frame for its shadow: pet.css body padding. None on Windows: the
# "transparent" window is not see-through there (the Form's light grey shows around the frame), so the window is exactly the frame and pet.js drops the padding (html.win).
# Linux: only a compositing window manager makes the window see-through; without one (a bare X
# session) the pet gets the same flat frame (pet.html?flat)
FLAT = sys.platform == "win32" or (LINUX and not desktop_linux.compositing())
MARGIN = 0 if FLAT else 12
BORDER = 4             # pet.css .card border
SNAP_PX = 16           # a pet dropped this close to a screen edge sits flush against it
CLICK_SLOP_PX = 2      # a mouse-up with the pet moved at most this much is a click, not a drag
REFRESH_EVERY_S = 15     # sessions quiet for 30 minutes drop out of the icon's count
PET_QUEUE_MAX = 500
MAX_MENU_SESSIONS = 12   # the firmware shows 12
NOTIFY_AGAIN_S = 20    # the same session, the same state: one notification per this many seconds
STATE_TEXT = {"idle": N_("待命"), "thinking": N_("思考中"), "working": N_("干活中"), "waiting": N_("等你批准"), "done": N_("完成"),
              "error": N_("出错了"), "sleeping": N_("睡着了")}
GAZE_EVERY_S = 1 / 15      # how often the pet looks where the mouse is
GAZE_SECTOR = 0.414        # tan 22.5°: the mouse's direction in eight sectors, plus "on the pet" for straight ahead


def load_themes() -> list:
    try:
        manifest = json.loads((PREVIEWS / "manifest.json").read_text(encoding="utf-8"))
        return [{"id": t["id"], "key": t.get("key"), "name": tr(t["name"]), "tagline": tr(t.get("tagline", "")), "min_fw": t.get("min_fw", 1),
                 "glow": t.get("glow"), "squad": t["scenes"]["squad"]} for t in manifest["themes"]]
    except (OSError, ValueError, KeyError) as e:
        log(f"cannot read the theme list: {e}")
        return [{"id": 1, "name": tr("经典"), "tagline": "", "min_fw": 1, "glow": None, "squad": None}]


def gaze_direction(dx: float, dy: float, dead: float) -> tuple:
    """(-1|0|1, -1|0|1) for a mouse at (dx, dy) from the pet's centre (y down): eight sectors of
    45°, and (0, 0) within `dead` pixels, i.e. on the pet itself."""
    ax, ay = abs(dx), abs(dy)
    if ax * ax + ay * ay < dead * dead:
        return 0, 0
    gx = (1 if dx > 0 else -1) if ax >= ay * GAZE_SECTOR else 0
    gy = (1 if dy > 0 else -1) if ay >= ax * GAZE_SECTOR else 0
    return gx, gy
