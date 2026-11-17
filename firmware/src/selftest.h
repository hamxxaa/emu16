#pragma once

// On-device bring-up self-tests. Each replaces the firmware and exercises one piece of hardware in
// isolation, so a wiring fault reads differently from a software one. Set DIAG to one value to run
// that test; Diag::None runs the firmware normally. The bracketed tag is which role the test needs.
enum class Diag {
    None,          // run the firmware
    Framebuffer,   // fill the TFT solid green                  [single role]
    AudioTone,     // a raw 440 Hz I2S tone, APU bypassed        [single/cpu roles]
    ApuBlip,       // the real APU plays a repeating blip         [single/cpu roles]
    WireLoopback,  // byte-perfect check of the inter-chip SPI    [cpu + ppu roles]
    TestPattern,   // send a bouncing sprite over the wire        [cpu role]
    TftBars,       // color-bar panel test on the display chip    [ppu role]
};
constexpr Diag DIAG = Diag::None;  // select the test to run

// Run the selected diagnostic. Returns true if one ran (the caller returns early); false for None.
bool selftest_setup();
bool selftest_loop();
