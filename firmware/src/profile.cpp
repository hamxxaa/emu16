// Phase timing accumulators (see profile.h). Compiled only with EMU_PROFILE.
#ifdef EMU_PROFILE
#include "profile.h"
#include "definitions.h"

static const char *const PHASE_NAMES[P_COUNT] = {
    "frame", "vm", "sys", "submit", "dma", "upload", "load", "wait", "xfer",
    "recv", "write", "compose", "convert", "cmp", "push", "idle", "print",
};
static const char *const COUNTER_NAMES[C_COUNT] = { "pushed", "bytes", "msgs" };

static uint32_t s_cur[P_COUNT];          // this frame
static uint32_t s_sum[P_COUNT];          // this window
static uint32_t s_max[P_COUNT];
static uint32_t s_cnt[C_COUNT];
static uint32_t s_frames = 0;
static uint32_t s_last_end = 0;          // micros() at the previous frame end
static uint32_t s_win_t0 = 0;            // millis() at the window start

void prof_add(ProfPhase p, uint32_t us)       { s_cur[p] += us; }
void prof_count(ProfCounter c, uint32_t v)    { s_cnt[c] += v; }
uint32_t prof_cur(ProfPhase p)                { return s_cur[p]; }

uint32_t ppu_prof_clock()                     { return micros(); }
void ppu_prof_compose(uint32_t us)            { s_cur[P_COMPOSE] += us; }

void prof_syscall(uint16_t num, uint32_t us)
{
    s_cur[P_SYS] += us;
    switch (num)
    {
    case SYSCALL_PPU_SUBMIT: s_cur[P_SUBMIT] += us; break;
    case SYSCALL_PPU_DMA:    s_cur[P_DMA]    += us; break;
    case SYSCALL_PPU_UPLOAD: s_cur[P_UPLOAD] += us; break;
    case SYSCALL_ASSET_LOAD: s_cur[P_LOAD]   += us; break;
    default: break;
    }
}

void prof_frame_end()
{
    uint32_t now = micros();
    if (s_last_end != 0) s_cur[P_FRAME] = now - s_last_end;
    s_last_end = now;
    for (int i = 0; i < P_COUNT; ++i)
    {
        s_sum[i] += s_cur[i];
        if (s_cur[i] > s_max[i]) s_max[i] = s_cur[i];
        s_cur[i] = 0;
    }
    ++s_frames;
}

void prof_report()
{
    uint32_t nowms = millis();
    if (s_win_t0 == 0) s_win_t0 = nowms;
    uint32_t win = nowms - s_win_t0;
    if (win < PROF_WINDOW_MS || s_frames == 0) return;

    uint32_t t0 = micros();
    char line[512];
    int n = snprintf(line, sizeof(line), "PROF n=%lu win=%lu", (unsigned long)s_frames, (unsigned long)win);
    for (int i = 0; i < P_COUNT && n < (int)sizeof(line); ++i)
        n += snprintf(line + n, sizeof(line) - n, " %s=%lu/%lu", PHASE_NAMES[i],
                      (unsigned long)(s_sum[i] / s_frames), (unsigned long)s_max[i]);
    for (int i = 0; i < C_COUNT && n < (int)sizeof(line); ++i)
        n += snprintf(line + n, sizeof(line) - n, " %s=%lu", COUNTER_NAMES[i], (unsigned long)s_cnt[i]);
    Serial.println(line);

    for (int i = 0; i < P_COUNT; ++i) s_sum[i] = s_max[i] = 0;
    for (int i = 0; i < C_COUNT; ++i) s_cnt[i] = 0;
    s_frames = 0;
    s_win_t0 = nowms;
    s_cur[P_PRINT] += micros() - t0;     // charged to the next frame, so phases still sum to frame
}
#endif
