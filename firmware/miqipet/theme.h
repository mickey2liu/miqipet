// Everything a theme may change, and everything of the sketch a theme may read.
// Adding one takes one theme_*.cpp and one entry in THEME_TABLE.
#pragma once
#include <Adafruit_GFX.h>
#include <U8g2_for_Adafruit_GFX.h>

// Ids are append-only and never reused: {"cfg":{"theme":N}} and NVS carry them. THEMES[0] is theme 1.
// THEME_TABLE_SITE is what the website shows (tools/build.py's site/clawd.js); the board and the
// desktop pet have every theme in THEME_TABLE, the ones past THEME_TABLE_SITE with ids from 101.
#define THEME_TABLE_SITE(X) X(THEME_CLASSIC) X(THEME_NOIR) X(THEME_PHOSPHOR) X(THEME_ARCADE) X(THEME_STAGE) \
                            X(THEME_METRO) X(THEME_TOWER) X(THEME_AQUARIUM)
#define THEME_TABLE(X) THEME_TABLE_SITE(X) X(THEME_DEPARTURES) X(THEME_GREENHOUSE) X(THEME_ORBIT)

#define RGB(r, g, b) (uint16_t)((((r) & 0xF8) << 8) | (((g) & 0xFC) << 3) | ((b) >> 3))

#define DISP_W 240
#define DISP_H 240

#define MAX_SESSIONS   12
#define MAX_FOLLOWERS  12                 // subagents remembered per session
#define PAGE_ROTATE_MS 5000UL             // a page's hold when Theme.pageMs is 0
#define SLIDE_FRAMES   6                  // a page change: 6 frames, 50 ms apart
#define SLIDE_FRAME_MS 50UL
#define FRAME_MS       100UL              // every other frame
#define PAGER_H        4                  // the built-in pager strip
#define TRANSITION_ONE 256                // progress of a finished page change

enum Mood {
  MOOD_IDLE, MOOD_THINKING, MOOD_WORKING, MOOD_WAITING,
  MOOD_DONE, MOOD_ERROR, MOOD_SLEEPING, MOOD_UNKNOWN
};

enum EyeStyle { EYES_SQUARE, EYES_SLASH };

// Each agent's logo as a character. rows is the 12x7 torso: B body, A accent,
// F face, anything else transparent. Columns below are in the same grid.
// Sleeping draws only rows 0/2/4/6, so a sprite must still read with those alone.
struct Skin {
  const char* src;
  const char* rows[7];
  uint16_t body, accent, face, eye;
  int8_t armL, armR;      // -1 = no arm
  int8_t legL, legR;
  uint8_t legW;
  int8_t eyeL, eyeR;      // eyeR -1 = single eye
  int8_t eyeY;
  EyeStyle eyes;
  bool knotHat;
};
#define SKIN_COUNT 9      // same agents in the same order in every theme
#define QD_GREEN RGB(42, 219, 92)   // Qoder's brand green, shared by the themes that keep it
#define AG_BLUE  RGB(61, 130, 255)  // Antigravity's logo: blue arch, red right shoulder, green left one
#define AG_RED   RGB(250, 90, 60)
#define AG_GREEN RGB(140, 200, 70)

// One role per field: nothing borrows a state colour for an unrelated job.
struct Palette {
  uint16_t bg, gap, waitFlash, errorFrame;
  uint16_t plate, tileBorder, text, tag, more;
  uint16_t pagerBg, pagerOn, pagerOff;
  uint16_t smoke, sleepTarget;   // sleeping creatures fade halfway to sleepTarget
  uint16_t toastBg, toastText;
  uint16_t state[7];             // indexed by Mood
  uint16_t fallback[6];          // body of an unknown agent
  uint16_t confetti[6];
};

struct IconSet {          // 7x7, one byte per row, bit 6 is the leftmost pixel
  const uint8_t* gearA; const uint8_t* gearB;
  const uint8_t* keysA; const uint8_t* keysB;
  const uint8_t* ask; const uint8_t* check; const uint8_t* cross; const uint8_t* zzz;
};

// Optional. A null hook means the built-in drawing, so a theme pays only for what it replaces.
// Hooks draw on `canvas`. Prefer pure functions of `now` and the session table: previews must loop,
// and a theme switch then leaves nothing behind. State a theme keeps anyway is reset in enter.
struct ThemeOps {
  void (*cellBg)(int16_t x, int16_t y, int16_t w, int16_t h, Mood m, unsigned long now);
  void (*tile)(int16_t x, int16_t y, int16_t w, int16_t h, Mood m, unsigned long now);
  void (*idleScreen)(unsigned long now);   // nobody connected
  void (*overlay)(unsigned long now);      // after the page, before the pager
  // Sessions first..first+count-1 (count <= perPage) in x [ox, ox+DISP_W), y [0, contentH). Fills its own background.
  // Null: the built-in grid of drawCell (1/2/3/4 split, a 3- or 4-column grid above 4).
  void (*page)(uint8_t first, uint8_t count, int16_t ox, int16_t contentH, unsigned long now);
  // The change from page `from` to page `to`, progress 1..TRANSITION_ONE over SLIDE_FRAMES frames.
  // Draws the whole content area; drawPage() draws either page. Null: the built-in slide to the left.
  void (*transition)(uint8_t from, uint8_t to, uint16_t progress, int16_t contentH, unsigned long now);
  // Rows the pager takes at the bottom, given the page count. Null: PAGER_H with more than one page, else 0.
  int16_t (*pagerHeight)(uint8_t pages);
  // Draws rows [y, y+h) whenever a session exists and h > 0. active is the page shown or being changed to.
  // Null: the built-in pager, which fills [y, y+h) and puts its page blocks in the bottom PAGER_H rows.
  void (*pager)(uint8_t pages, uint8_t active, int16_t y, int16_t h, unsigned long now);
  void (*toast)(const char* text, unsigned long now);   // settings confirmation, 3 s. Null: a band above the pager
  void (*enter)(unsigned long now);   // T just became this theme (boot, cfg): reset private state. Must not draw
};

// Page previews only (render.py); the device never reads it. 0 = the scene file's value, 10 fps.
// fps is 20, 10, 5, 4, 2 or 1; each preview frame is the frame on screen at that instant.
struct PreviewLoop {
  uint16_t settleMs, loopMs;
  uint8_t fps;
};
enum { PREVIEW_SQUAD, PREVIEW_SOLO, PREVIEW_EMPTY, PREVIEW_COUNT };

struct Theme {
  uint8_t id;
  const char* key;
  const char* name;        // shown on the device and the page; at most 8 Chinese characters
  const char* tagline;     // the rest of this line is only for the page's manifest
  uint32_t glow;           // 0xRRGGBB
  uint8_t minFw;           // firmware build that first shipped this theme
  uint8_t perPage;         // sessions per page, 1..MAX_SESSIONS; MAX_SESSIONS means one page, no paging
  uint16_t pageMs;         // a page's hold before the next page change; 0 = PAGE_ROTATE_MS.
                           // On the host's 5 ms loop a full page cycle is pageMs + 305 ms.
  Palette pal;
  const Skin* skins;
  const uint32_t* knot;    // Codex hat, 30x30, one word per row, bit 29 is the leftmost pixel
  IconSet icons;
  ThemeOps ops;
  PreviewLoop preview[PREVIEW_COUNT];   // squad, solo, empty
};

#define DECLARE_THEME(t) extern const Theme t;
THEME_TABLE(DECLARE_THEME)
#undef DECLARE_THEME

extern const uint32_t KNOT_LOGO[30];

// ── The squad, owned and written by the sketch. Themes only read it. ──

struct Follower {          // a subagent above its session's creature
  char id[7];
  Mood mood;
  bool leaving;            // SubagentStop came: celebrating, removed after FOLLOWER_LEAVE_MS
  bool betweenTools;
  unsigned long bornMs, moodSinceMs, lastEventMs;
};

struct Session {
  char id[9];
  char name[65];    // working directory, UTF-8
  char title[65];   // session title, kept once known
  char src[3];      // "CC", "CX", "OC", "PI", "DS", "WB", "CU", "QD", "AG" or another agent's tag, may be empty
  Mood mood;        // what the screen shows: own, or waiting for a follower
  Mood own;         // the main agent's state
  unsigned long ownSinceMs;
  Mood beforeCompact;  // own when compaction began, MOOD_UNKNOWN when not compacting
  Follower followers[MAX_FOLLOWERS];
  uint8_t followerCount;
  uint8_t color;    // index into Palette.fallback for an unknown agent
  unsigned long lastEventMs;
  bool quiet;                              // urgent state that shouldn't jump pages
  unsigned long moodSinceMs;
};

// The frame, DISP_W x DISP_H, pushed whole every frame. On the board its 115 KB are a static array,
// not the heap: no boot can then fail to find them in one piece, a build that has no room fails to link.
#ifdef CLAWD_HOST
typedef GFXcanvas16 FrameCanvas;
#else
struct FrameCanvas : GFXcanvas16 {
  explicit FrameCanvas(uint16_t* pixels) : GFXcanvas16(DISP_W, DISP_H, false) { buffer = pixels; }
};
// One block of heap for the theme drawing now, for scratch too big to sit in RAM while other themes
// draw. Call it at the top of every hook that uses it: the same block comes back until the theme
// changes, when the sketch frees it. Contents start undefined. Null when the heap can't give it:
// draw without. Host builds have no such limit and no such function: use a static there.
void* themeScratch(size_t bytes);
#endif
extern FrameCanvas canvas;

// ── Drawing shared by the sketch and the themes. In the header and static, not in the sketch: a
// theme built as its own module then carries its own copy and needs nothing new from the app's main module. ──

// A torso cell's letter, 0 where the sprite is clear or outside the grid
static char torsoAt(const Skin& k, int8_t r, int8_t c) {
  if (r < 0 || r > 6 || c < 0 || c > 11) return 0;
  char p = k.rows[r][c];
  return p == 'B' || p == 'A' || p == 'F' ? p : 0;
}

// The same, with the two rows of legs under the torso counting as solid
static bool torsoSolid(const Skin& k, int8_t r, int8_t c) {
  if (r == 7 || r == 8) return (c >= k.legL && c < k.legL + k.legW) || (c >= k.legR && c < k.legR + k.legW);
  return torsoAt(k, r, c);
}

// From SMOOTH_U up a cell is big enough for a sprite's staircases to show as saw teeth, so they are
// drawn as slopes: a corner sticking out of a staircase loses a triangle, the notch beside it gains
// one, and the two meet in one line. A staircase is a step of one cell (an edge one cell long between
// an outer and an inner corner); corners without one, a rectangle's, stay square.
#define SMOOTH_U 3

// An edge of the outline, walked from a corner of cell (r, c) one cell at a time by (sr, sc), with
// the sprite on one side and the background (nr, nc) away on the other. solid: the cells walked are
// the sprite's (an outer corner), else the background's (an inner one). Returns its length when it
// ends in a corner of the other kind, 0 when it does not: only such an edge is a step.
static uint8_t stepEdge(const Skin& k, int8_t r, int8_t c, int8_t sr, int8_t sc, int8_t nr, int8_t nc, bool solid) {
  for (uint8_t n = 1;; n++) {
    int8_t rr = r + n * sr, cc = c + n * sc;
    if (rr > 8) return 0;                                        // down a leg to the ground
    // Only an edge going down runs on along a leg; legs set in from the last row's ends are no step
    bool here = sc ? torsoAt(k, rr, cc) : torsoSolid(k, rr, cc);
    bool there = sc ? torsoAt(k, rr + nr, cc + nc) : torsoSolid(k, rr + nr, cc + nc);
    if (solid ? (here && !there) : (!here && there)) continue;   // the edge goes on
    return here == there && (bool)here == solid ? n : 0;         // both solid after an outer corner, both clear after an inner
  }
}

// How far a slope reaches along an edge from its corner: half a step, a whole cell at most
static int8_t slopeLeg(uint8_t edge, uint8_t u) { return edge >= 2 ? u : u / 2; }

// Pixels of row j (counted from the corner) inside the triangle with legs lh along the row and lv
// across the rows. A pixel whose centre is on the slope belongs to an outer corner's cut, not to an
// inner corner's fill, so the two never overlap or leave a gap.
static int8_t slopeRow(int8_t lh, int8_t lv, int8_t j, bool cut) {
  int16_t n = 2 * lh * lv - (2 * j + 1) * lh;
  if (cut) return n >= lv ? (n - lv) / (2 * lv) + 1 : 0;
  return n > lv ? (n + lv - 1) / (2 * lv) : 0;
}

// A skin's 12x7 torso with its top left at (x, y), u pixels a cell. ink: each row's colours for B, A
// and F cells (a theme may band the rows). The sketch's drawCreature draws its torsos with this, and
// so does a theme that draws its creatures itself.
static void drawSkin(const Skin& k, const uint16_t ink[7][3], int16_t x, int16_t y, uint8_t u) {
  const bool smooth = u >= SMOOTH_U;
  for (uint8_t r = 0; r < 7; r++) {
    for (uint8_t c = 0; c < 12; c++) {
      char p = torsoAt(k, r, c);
      int16_t cx = x + c * u, cy = y + r * u;
      if (!smooth) {
        if (p) canvas.fillRect(cx, cy, u, u, ink[r][p == 'B' ? 0 : p == 'A' ? 1 : 2]);
        continue;
      }
      // Corners: 0 top left, 1 top right, 2 bottom left, 3 bottom right. lh/lv: a cut's legs
      int8_t lh[4] = {0, 0, 0, 0}, lv[4] = {0, 0, 0, 0};
      bool any = false;
      for (uint8_t q = 0; q < 4; q++) {
        int8_t dr = q < 2 ? -1 : 1, dc = q % 2 ? 1 : -1;
        char v = torsoAt(k, r + dr, c), h = torsoAt(k, r, c + dc);
        if (p) {
          if (torsoSolid(k, r + dr, c) || h) continue;           // not a corner; a leg hangs from it
          uint8_t down = stepEdge(k, r, c, -dr, 0, 0, dc, true), along = stepEdge(k, r, c, 0, -dc, dr, 0, true);
          if (down != 1 && along != 1) continue;
          lv[q] = slopeLeg(down, u);
          lh[q] = slopeLeg(along, u);
          any = true;
        } else if (v && h && torsoAt(k, r + dr, c + dc)) {
          uint8_t down = stepEdge(k, r, c, -dr, 0, 0, dc, false), along = stepEdge(k, r, c, 0, -dc, dr, 0, false);
          if (down != 1 && along != 1) continue;
          int8_t fv = slopeLeg(down, u), fh = slopeLeg(along, u);
          uint16_t fill = ink[r + dr][v == 'B' ? 0 : v == 'A' ? 1 : 2];   // the colour of the cell above or below
          for (int8_t j = 0; j < fv; j++) {
            int8_t w = slopeRow(fh, fv, j, false);
            if (w > 0) canvas.fillRect(dc < 0 ? cx : cx + u - w, dr < 0 ? cy + j : cy + u - 1 - j, w, 1, fill);
          }
        }
      }
      if (!p) continue;
      uint16_t col = ink[r][p == 'B' ? 0 : p == 'A' ? 1 : 2];
      if (!any) {
        canvas.fillRect(cx, cy, u, u, col);
        continue;
      }
      for (int8_t j = 0; j < u; j++) {
        int8_t in[4];
        for (uint8_t q = 0; q < 4; q++) {
          int8_t jj = q < 2 ? j : u - 1 - j;
          in[q] = lv[q] && jj < lv[q] ? slopeRow(lh[q], lv[q], jj, true) : 0;
        }
        int8_t li = in[0] > in[2] ? in[0] : in[2], ri = in[1] > in[3] ? in[1] : in[3];
        if (u - li - ri > 0) canvas.fillRect(cx + li, cy + j, u - li - ri, 1, col);
      }
    }
  }
}

// The 7x7 state icons drawn fine: from two pixels a cell up, an icon the table knows is drawn from
// its 14x14 twin, the same shape and weight with its curves and diagonals at half the step. Themes
// keep giving 7x7 rows (Theme.icons, their own glyphs); the twin is found by the rows' content, so a
// theme's own icon that has none (keys, hammers: all right angles) is drawn as it is.
struct FineIcon { uint8_t coarse[7]; uint16_t rows[14]; };   // bit 13 is the leftmost cell
static const FineIcon FINE_ICONS[] = {
  {{0x08,0x5D,0x3E,0x77,0x3E,0x5D,0x08}, {0x00C0,0x08C4,0x1FFE,0x0FFC,0x0FFC,0x0F3C,0x3E1F,0x3E1F,0x0F3C,0x0FFC,0x0FFC,0x1FFE,0x08C4,0x00C0}},   // gear A
  {{0x22,0x1C,0x3E,0x36,0x3E,0x1C,0x22}, {0x0330,0x0738,0x03F0,0x17FA,0x3FFF,0x3F3F,0x0E1C,0x0E1C,0x3F3F,0x3FFF,0x17FA,0x03F0,0x0738,0x0330}},   // gear B
  {{0x3E,0x63,0x03,0x0E,0x08,0x00,0x08}, {0x03F0,0x0FFC,0x1E1E,0x1C0E,0x000E,0x001E,0x007C,0x00F0,0x01C0,0x01C0,0x0000,0x01C0,0x01C0,0x0000}},   // ask
  {{0x00,0x01,0x03,0x46,0x6C,0x38,0x10}, {0x0000,0x0000,0x0003,0x0007,0x000F,0x001E,0x183C,0x3C78,0x3EF0,0x1FE0,0x0FC0,0x0780,0x0300,0x0000}},   // check
  {{0x63,0x77,0x3E,0x1C,0x3E,0x77,0x63}, {0x1806,0x3C0F,0x3E1F,0x1F3E,0x0FFC,0x07F8,0x03F0,0x03F0,0x07F8,0x0FFC,0x1F3E,0x3E1F,0x3C0F,0x1806}},   // cross
  {{0x7F,0x03,0x06,0x0C,0x18,0x30,0x7F}, {0x3FFF,0x3FFF,0x000F,0x001E,0x003C,0x0078,0x00F0,0x01E0,0x03C0,0x0780,0x0F00,0x1E00,0x3FFF,0x3FFF}},   // zzz
  {{0x08,0x49,0x2A,0x63,0x2A,0x49,0x08}, {0x00C0,0x00C0,0x30C3,0x18C6,0x0CCC,0x0618,0x3C0F,0x3C0F,0x0618,0x0CCC,0x18C6,0x30C3,0x00C0,0x00C0}},   // thin gear A
  {{0x22,0x14,0x22,0x41,0x22,0x14,0x22}, {0x0C0C,0x0618,0x03F0,0x0618,0x0C0C,0x1806,0x3003,0x3003,0x1806,0x0C0C,0x0618,0x03F0,0x0618,0x0C0C}},   // thin gear B
  {{0x1C,0x22,0x02,0x0C,0x08,0x00,0x08}, {0x01E0,0x07F8,0x0E1C,0x0C0C,0x000C,0x001C,0x0078,0x00E0,0x00C0,0x00C0,0x0000,0x0000,0x00C0,0x00C0}},   // thin ask
  {{0x00,0x01,0x02,0x44,0x28,0x10,0x00}, {0x0000,0x0000,0x0003,0x0007,0x000E,0x001C,0x3038,0x3870,0x1CE0,0x0FC0,0x0780,0x0300,0x0000,0x0000}},   // thin check
  {{0x41,0x22,0x14,0x08,0x14,0x22,0x41}, {0x3003,0x3807,0x1C0E,0x0E1C,0x0738,0x03F0,0x01E0,0x01E0,0x03F0,0x0738,0x0E1C,0x1C0E,0x3807,0x3003}},   // thin cross
  {{0x7C,0x08,0x10,0x20,0x7C,0x00,0x00}, {0x3FF0,0x3FF0,0x0070,0x00E0,0x01C0,0x0380,0x0700,0x0E00,0x3FF0,0x3FF0,0x0000,0x0000,0x0000,0x0000}},   // thin zzz
};

// A 7x7 icon at u pixels a cell with its top left at (x, y), fine when it can be
static void drawGlyph(int16_t x, int16_t y, const uint8_t* rows, uint8_t u, uint16_t col) {
  const FineIcon* fine = nullptr;
  if (u >= 2) {
    for (const FineIcon& f : FINE_ICONS) {
      uint8_t i = 0;
      while (i < 7 && f.coarse[i] == rows[i]) i++;
      if (i == 7) { fine = &f; break; }
    }
  }
  // A fine cell is u half pixels: at an odd u cells are (u-1)/2 and (u+1)/2 pixels by turns
  const uint8_t n = fine ? 14 : 7, h = fine ? u : 2 * u;
  for (uint8_t r = 0; r < n; r++) {
    uint16_t bits = fine ? fine->rows[r] : rows[r];
    int16_t top = r * h / 2, rh = (r + 1) * h / 2 - top;
    for (uint8_t c = 0; c < n;) {
      if (!(bits >> (n - 1 - c) & 1)) { c++; continue; }
      uint8_t e = c + 1;
      while (e < n && (bits >> (n - 1 - e) & 1)) e++;
      canvas.fillRect(x + c * h / 2, y + top, e * h / 2 - c * h / 2, rh, col);
      c = e;
    }
  }
}
extern const Theme* T;                     // the theme drawing now
extern U8G2_FOR_ADAFRUIT_GFX labelFont;    // wqy12 gb2312b (GB2312 level 1 + punctuation), transparent; don't change its font
extern Session sessions[MAX_SESSIONS];     // in arrival order; positions are stable
extern uint8_t sessionCount;
extern uint8_t currentPage;                // the page shown, or being left while slideTo >= 0
extern int8_t slideTo;                     // the page being changed to, -1 when no page change is on
extern unsigned long slideStartMs;         // when the page change began

// Where the squad looks: -1, 0 or 1 on each axis, (0, 0) straight ahead; y grows downwards. The
// board never changes it (its eyes look ahead, or wander on their own). The desktop pet's host
// feeds the mouse's direction in (clawd_gaze in the wasm shim), and creatures that can look
// (open eyes, awake) shift their eyes that way; a non-zero gaze replaces thinking's look-around.
struct Gaze { int8_t x, y; };
extern Gaze gaze;

// Host builds only (tools/preview/shim defines CLAWD_HOST): where a creature was just drawn, so the
// desktop pet knows which session is under the mouse. drawCreature() calls it; a theme that draws
// its creatures itself (arcade) calls it too. (src, color, sinceMs) are the session's or the
// follower's, as drawCreature gets them; the box is the 12u x 9u torso cell. Nothing on the board.
#ifdef CLAWD_HOST
void hostCreature(const char* src, uint8_t color, unsigned long sinceMs, int16_t x, int16_t y, int16_t w, int16_t h);
#define HOST_CREATURE(...) hostCreature(__VA_ARGS__)
#else
#define HOST_CREATURE(...) ((void)0)
#endif

inline bool isUrgent(Mood m) { return m == MOOD_WAITING || m == MOOD_ERROR; }   // waiting or error
bool isAlerting(const Session& s);         // urgent and not quiet: the states that jump pages and blink the pager
int8_t heldUrgent(unsigned long now);      // index of the urgent session the screen is holding on, -1 if none
uint8_t pageCount();                       // pages at T->perPage, at least 1
uint16_t slideProgress(unsigned long now); // 1..TRANSITION_ONE while slideTo >= 0, 0 otherwise
const char* labelOf(const Session& s);     // title, or the directory until a title is known
uint16_t stateColor(Mood m);               // T's colour for a state; MOOD_UNKNOWN reads as idle
uint16_t dimColor(uint16_t c);             // halfway to T->pal.sleepTarget, as sleeping creatures are
const uint8_t* iconFor(Mood m, unsigned long now);   // T's 7x7 state icon, animated; null for idle
const Skin& skinFor(const char* src);      // T's skin for an agent tag; skins[0] for an unknown one
// How many entries T->skins has. SKIN_COUNT for every theme compiled with this sketch; a theme module
// built separately before an agent was added has fewer (the host sets this before switching to one), and
// skinFor() must not read past them. A newer module's extra entries are simply never looked at.
extern uint8_t themeSkins;
// 7x7 icon at unit u, on a T->pal.plate square from (x-u, y-u) sized 9u
void drawIcon(int16_t x, int16_t y, const uint8_t* rows, uint8_t u, uint16_t col);
// 12x9-unit creature, bottom-left at (x, feetY); color: Session.color; tinted: body in the waiting colour
void drawCreature(const char* src, uint8_t color, Mood mood, unsigned long sinceMs, bool tinted,
                  int16_t x, int16_t feetY, uint8_t u, unsigned long now);
// A session's followers in one row centred in [x, x+w), feet at feetY, unit fu; "+N" when they don't fit
void drawFollowers(const Session& s, int16_t x, int16_t w, int16_t feetY, uint8_t fu, unsigned long now);
// Copies text into out, cut on a UTF-8 boundary to at most maxW pixels in labelFont; returns its width
int16_t fitLabel(char* out, size_t size, const char* text, int16_t maxW);
// Left-aligned labelFont text, cut to maxW pixels; returns the width drawn
int16_t drawLabel(const char* text, int16_t x, int16_t baselineY, int16_t maxW, uint16_t col);
void drawLabelCentered(const char* text, int16_t baselineY, uint16_t col);   // centred on the screen, uncut
// The built-in tile of one session: background, creature, followers, icon, label, agent tag
void drawCell(const Session& s, int16_t x, int16_t y, int16_t w, int16_t h, unsigned long now);
// Page `page` at x offset ox: T->ops.page, or the built-in grid
void drawPage(uint8_t page, int16_t ox, int16_t contentH, unsigned long now);
