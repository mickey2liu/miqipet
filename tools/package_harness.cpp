// tools/preview/harness.cpp, plus a theme chosen before the first frame, so a style
// package can be run like a built-in theme. tools/package.py links it as a main module for node
// (same exports as web/clawd.js) and uses it for a package's preview and the frame-by-frame check.
//
//   package_harness [--package FILE.wasm | --use ID] --scene FILE [--hashes FILE] [--frames FILE] [--report FILE]
//   package_harness [--package FILE.wasm | --use ID] --theme-info
//
//   --package     dlopen the side module and switch to its clawd_package_theme() right after setup()
//   --use         the same with a built-in theme, through findTheme()
//   --theme-info  the chosen theme as JSON (the fields render.py reads from harness --themes)
//
// Both switch through useTheme(), as the page's clawd_use() and clawd_theme() do: no cfg line, no
// toast. harness.cpp is included whole, its main() renamed; this file's main() parses the options
// and runs the scene with harness.cpp's own readScene() and frame hook.
#define main clawd_preview_harness_main
#include "harness.cpp"
#undef main

#include <dlfcn.h>

static const Theme* g_use = nullptr;

static void runSceneWith(const std::vector<Event>& events, unsigned long endMs) {
  setup();
  if (g_use) useTheme(g_use, millis());
  size_t next = 0;
  while (g_host_ms < endMs) {
    while (next < events.size() && events[next].t <= g_host_ms) {
      const Event& e = events[next++];
      if (e.record >= 0) g_record = e.record;
      Serial.rx.append(e.text);
    }
    loop();
  }
}

static void printJsonString(const char* s) {
  putchar('"');
  for (; *s; s++) {
    if (*s == '"' || *s == '\\') putchar('\\');
    if ((unsigned char)*s < 0x20) printf("\\u%04x", *s);
    else putchar(*s);
  }
  putchar('"');
}

static void printTheme(const Theme* t) {
  printf("{\"id\":%u,\"key\":", t->id);
  printJsonString(t->key);
  printf(",\"name\":");
  printJsonString(t->name);
  printf(",\"tagline\":");
  printJsonString(t->tagline);
  printf(",\"glow\":\"#%06x\",\"min_fw\":%u,\"per_page\":%u,\"page_ms\":%u,\"preview\":{", (unsigned)t->glow, t->minFw,
         t->perPage, t->pageMs);
  const char* const names[PREVIEW_COUNT] = {"squad", "solo", "empty"};
  for (int i = 0; i < PREVIEW_COUNT; i++) {
    const PreviewLoop& l = t->preview[i];
    printf("%s\"%s\":{\"settle_ms\":%u,\"loop_ms\":%u,\"fps\":%u}", i ? "," : "", names[i], l.settleMs, l.loopMs, l.fps);
  }
  printf("}}\n");
}

int main(int argc, char** argv) {
  const char* scene = nullptr;
  const char* report = nullptr;
  bool info = false;
  for (int i = 1; i < argc; i++) {
    std::string a = argv[i];
    if (a == "--theme-info") {
      info = true;
    } else if (i + 1 >= argc) {
      return 2;
    } else if (a == "--package") {
      const char* path = argv[++i];
      void* lib = dlopen(path, RTLD_NOW | RTLD_LOCAL);
      if (!lib) {
        fprintf(stderr, "dlopen %s: %s\n", path, dlerror());
        return 3;
      }
      auto entry = (const Theme* (*)())dlsym(lib, "clawd_package_theme");
      if (!entry) {
        fprintf(stderr, "%s: no clawd_package_theme()\n", path);
        return 3;
      }
      g_use = entry();
      auto skins = (int (*)())dlsym(lib, "clawd_package_skins");   // missing: built when there were 7
      themeSkins = skins ? skins() : 7;
    } else if (a == "--use") {
      g_use = findTheme(atoi(argv[++i]));
      if (!g_use) return 3;
    } else if (a == "--scene") {
      scene = argv[++i];
    } else if (a == "--hashes") {
      g_hashes = fopen(argv[++i], "w");
    } else if (a == "--frames") {
      g_frames = fopen(argv[++i], "wb");
    } else if (a == "--report") {
      report = argv[++i];
    } else {
      return 2;
    }
  }
  if (info) {
    printTheme(g_use ? g_use : THEMES[0]);
    return 0;
  }
  std::vector<Event> events;
  unsigned long endMs = 0;
  if (!scene || !readScene(scene, events, endMs)) return 2;
  runSceneWith(events, endMs);
  if (g_hashes) fclose(g_hashes);
  if (g_frames) fclose(g_frames);
  if (report) writeReport(report);
  return 0;
}
