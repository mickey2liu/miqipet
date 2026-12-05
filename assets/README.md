# assets/

| File | What it is |
|---|---|
| `app-icon.svg` | MiqiPet macOS app icon source, 1024x1024. The squircle (22.37 % corner radius, continuous curvature) is drawn into the image on a transparent background, with the navy tile, 1.5 px inner rim, coral glow and the sticker mark inlined (ids prefixed `mqi-`). |
| `app-icon-1024.png` | Rasterised `app-icon.svg`, the master for the 64 px and larger icon sizes. |
| `app-icon-small.svg` | Small-size variant of the app icon for the 16 px and 32 px `.icns` slots, where the sticker mark turns to mush: same squircle and navy tile (ids prefixed `mqs-`), but a flat simplified head (coral head and ears, antenna with cyan LED, dark visor with two cyan eyes) drawn on a 16-unit grid so it stays crisp at 16 / 32 px. |
| `menubar.svg` | Menu bar glyph source (18x18 viewBox, single colour, visor cut out as a hole); `tools/icons.py` renders it. |
| `menubar.png`, `menubar@2x.png` | Menu bar icon (black, used as a macOS template image). |
| `menubar-waiting*.png`, `menubar-error*.png` | Menu bar icon tinted for the waiting / error states. |
| `styles.pub` | Ed25519 public key that verifies style packages signed by `tools/package.py`. The app does not load style packages; the key stays with the packaging tool. |
| `release.pub` | Ed25519 public key the app uses to verify `.sig` update signatures (see `updater.py`). |

## Regenerating

Menu bar icons (Python stdlib only, but needs `rsvg-convert`: `brew install librsvg`):

```bash
uv run tools/icons.py
```

App icon PNG (needs `rsvg-convert`, `brew install librsvg`):

```bash
rsvg-convert -w 1024 assets/app-icon.svg -o assets/app-icon-1024.png
```

## .icns

The `.icns` bundle is not checked in; make it at packaging time with `iconutil`. The 16 px and 32 px slots (`icon_16x16`, `icon_16x16@2x`, `icon_32x32`) come from `app-icon-small.svg` (needs `rsvg-convert`), everything from `icon_32x32@2x` (64 px) up from the 1024 PNG:

```bash
mkdir AppIcon.iconset
rsvg-convert -w 16 assets/app-icon-small.svg -o AppIcon.iconset/icon_16x16.png
rsvg-convert -w 32 assets/app-icon-small.svg -o AppIcon.iconset/icon_16x16@2x.png
rsvg-convert -w 32 assets/app-icon-small.svg -o AppIcon.iconset/icon_32x32.png
sips -z 64 64 assets/app-icon-1024.png --out AppIcon.iconset/icon_32x32@2x.png
for s in 128 256 512; do
  sips -z $s $s assets/app-icon-1024.png --out AppIcon.iconset/icon_${s}x${s}.png
  sips -z $((s*2)) $((s*2)) assets/app-icon-1024.png --out AppIcon.iconset/icon_${s}x${s}@2x.png
done
iconutil -c icns AppIcon.iconset -o AppIcon.icns
```
