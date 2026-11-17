// board.h — which role this chip plays: single-chip, the CPU chip of a pair, or the PPU chip.
//
// The single/cpu/ppu environments fix the role at build time. The auto environment (WIRE_ROLE_AUTO)
// reads it from the carrier board at boot; see board.cpp.
#pragma once
#include <cstdint>

enum BoardRole : uint8_t { ROLE_SINGLE, ROLE_CPU, ROLE_PPU };

#if (defined(WIRE_ROLE_AUTO) + defined(WIRE_ROLE_CPU) + defined(WIRE_ROLE_PPU)) > 1
  #error "define at most one of WIRE_ROLE_AUTO / WIRE_ROLE_CPU / WIRE_ROLE_PPU"
#endif

#if defined(WIRE_ROLE_AUTO)
  #define ROLE_AUTO 1
  extern BoardRole g_board_role;
  #define BOARD_ROLE g_board_role
#elif defined(WIRE_ROLE_CPU)
  #define ROLE_AUTO 0
  #define BOARD_ROLE ROLE_CPU
#elif defined(WIRE_ROLE_PPU)
  #define ROLE_AUTO 0
  #define BOARD_ROLE ROLE_PPU
#else
  #define ROLE_AUTO 0
  #define BOARD_ROLE ROLE_SINGLE
#endif

#define ROLE_IS_SINGLE (BOARD_ROLE == ROLE_SINGLE)
#define ROLE_IS_CPU    (BOARD_ROLE == ROLE_CPU)
#define ROLE_IS_PPU    (BOARD_ROLE == ROLE_PPU)

#if ROLE_AUTO
void board_detect();       // call once in setup(), before any display or wire code
void board_mode_watch();   // call from a loop on the CPU-socket chip; restarts if the mode changed
void board_restart(const char *why);   // display gate off, then restart this chip
#else
static inline void board_detect() {}
static inline void board_mode_watch() {}
static inline void board_restart(const char *) {}
#endif
