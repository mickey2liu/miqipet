// The entry point of a style package (styles/<key>/theme.cpp, built by tools/package.py into a
// side module, theme.wasm). tools/build.py and tools/package.py force-include this header, so a
// package's source is an ordinary firmware theme_*.cpp (it includes "theme.h" itself) whose last
// line is
//
//   CLAWD_PACKAGE_THEME(THEME_X)
//
// The page loads theme.wasm with loadDynamicLibrary(), calls clawd_package_theme() for the Theme and
// hands it to the main module's clawd_use() (web/screen.js, usePackage()). The theme never joins
// THEMES[]: its id is only a number to show, and the package's key is its identity.
#pragma once
#include "theme.h"

// clawd_package_skins() tells the main module how many agents the theme's SKINS has (SKIN_COUNT when
// it was built), so a main module that knows more agents does not read past them. Packages built
// before it existed have 7.
#define CLAWD_PACKAGE_THEME(theme)                                                                  \
  extern "C" __attribute__((used, visibility("default"))) const Theme* clawd_package_theme() {     \
    return &(theme);                                                                                \
  }                                                                                                 \
  extern "C" __attribute__((used, visibility("default"))) int clawd_package_skins() {              \
    return SKIN_COUNT;                                                                              \
  }
