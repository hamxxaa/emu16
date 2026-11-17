// Boot-time role detection on the carrier board (auto environment only).
#include "board.h"

#if ROLE_AUTO
#include <Arduino.h>
#include "hw_pins.h"

BoardRole g_board_role = ROLE_CPU;   // until detected: the role that leaves the display gate off

static constexpr int      DET_SAMPLES     = 16;
static constexpr int      DET_SAMPLE_MS   = 5;
static constexpr int      DET_ROUNDS      = 10;
static constexpr uint32_t MODE_CHANGE_MS  = 100;

static void gate_off() { digitalWrite(GATE_OE_PIN, HIGH); pinMode(GATE_OE_PIN, OUTPUT); }
static void gate_on()  { digitalWrite(GATE_OE_PIN, LOW);  pinMode(GATE_OE_PIN, OUTPUT); }

// Count how many of DET_SAMPLES reads of PPU_DET are high.
static int ppu_det_highs()
{
    int highs = 0;
    for (int i = 0; i < DET_SAMPLES; ++i) { highs += digitalRead(PPU_DET_PIN); delay(DET_SAMPLE_MS); }
    return highs;
}

void board_detect()
{
    // The PPU socket ties the strap to GND through 1k; the CPU socket leaves it open.
    pinMode(ROLE_STRAP_PIN, INPUT_PULLUP);
    delay(2);
    bool ppu_socket = digitalRead(ROLE_STRAP_PIN) == LOW;
    pinMode(ROLE_STRAP_PIN, INPUT);
    if (ppu_socket)
    {
        g_board_role = ROLE_PPU;
        Serial.println("board: role = PPU (strap low)");
        return;
    }

    // CPU socket. PPU_DET is the other chip's EN line behind 470k: no internal pull, it would
    // divide the level. The gate stays off unless every round says the PPU chip is absent.
    gate_off();
    pinMode(PPU_DET_PIN, INPUT);
    int highs = 0;
    bool settled = false;
    for (int round = 0; round < DET_ROUNDS && !settled; ++round)
    {
        highs = ppu_det_highs();
        settled = highs <= 2 || highs >= DET_SAMPLES - 2;
    }
    if (settled && highs <= 2)
    {
        g_board_role = ROLE_SINGLE;
        gate_on();
        Serial.println("board: role = single (PPU_DET low, display gate on)");
    }
    else
    {
        g_board_role = ROLE_CPU;
        Serial.printf("board: role = CPU (PPU_DET %d/%d high%s)\n", highs, DET_SAMPLES,
                      settled ? "" : ", unstable: gate left off");
    }
}

void board_mode_watch()
{
    if (g_board_role == ROLE_PPU) return;
    static uint32_t since = 0;
    int expected = g_board_role == ROLE_CPU ? HIGH : LOW;
    if (digitalRead(PPU_DET_PIN) == expected) { since = 0; return; }
    uint32_t now = millis();
    if (since == 0) { since = now ? now : 1; return; }
    if (now - since < MODE_CHANGE_MS) return;
    board_restart("PPU_DET changed");
}

void board_restart(const char *why)
{
    if (g_board_role != ROLE_PPU) gate_off();   // first: the other chip may be about to drive the display
    Serial.printf("board: %s, restarting\n", why);
    Serial.flush();
    ESP.restart();
}
#endif
