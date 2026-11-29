// Bring-up test for U1 on the carrier circuit. Type a letter in the serial monitor:
//   t  tone on the amplifier (2 s)          s  microSD card: type, size, files
//   b  buttons (prints presses for 20 s)     d  display through the gate (single-chip mode)
//   m  mode and role lines (IO2, IO41)       v  battery sense (IO1)
// Pin numbers are the firmware's (firmware/src/hw_pins.h).
#include <Arduino.h>
#include <SD.h>
#include <SPI.h>
#include <TFT_eSPI.h>
#include <driver/i2s.h>

static const int I2S_BCLK = 13, I2S_LRC = 14, I2S_DOUT = 3;
static const int SD_SCK = 39, SD_MISO = 40, SD_MOSI = 47, SD_CS = 38;
static const int GATE_OE = 42, PPU_DET = 2, ROLE_STRAP = 41, BAT_SENSE = 1;
static const struct { const char *name; int pin; } BUTTONS[] = {
    {"LEFT", 4}, {"UP", 5}, {"RIGHT", 6}, {"DOWN", 7},
    {"A", 15}, {"B", 16}, {"X", 17}, {"Y", 18}, {"DEBUG", 21},
};

static TFT_eSPI tft;
static SPIClass sd_spi(FSPI);
static bool i2s_ready = false;

static void menu() {
    Serial.println();
    Serial.println("EMU16 board test. Type a letter:");
    Serial.println("  t  tone on the amplifier      s  microSD card");
    Serial.println("  b  buttons (20 s)             d  display (single-chip, through the gate)");
    Serial.println("  m  mode and role lines        v  battery sense");
}

static void tone_test() {
    if (!i2s_ready) {
        i2s_config_t cfg = {};
        cfg.mode = (i2s_mode_t)(I2S_MODE_MASTER | I2S_MODE_TX);
        cfg.sample_rate = 22050;
        cfg.bits_per_sample = I2S_BITS_PER_SAMPLE_16BIT;
        cfg.channel_format = I2S_CHANNEL_FMT_RIGHT_LEFT;
        cfg.communication_format = I2S_COMM_FORMAT_STAND_I2S;
        cfg.dma_buf_count = 4;
        cfg.dma_buf_len = 256;
        cfg.tx_desc_auto_clear = true;
        i2s_pin_config_t pins = {};
        pins.mck_io_num = I2S_PIN_NO_CHANGE;
        pins.bck_io_num = I2S_BCLK;
        pins.ws_io_num = I2S_LRC;
        pins.data_out_num = I2S_DOUT;
        pins.data_in_num = I2S_PIN_NO_CHANGE;
        if (i2s_driver_install(I2S_NUM_0, &cfg, 0, NULL) != ESP_OK || i2s_set_pin(I2S_NUM_0, &pins) != ESP_OK) {
            Serial.println("I2S setup failed");
            return;
        }
        i2s_ready = true;
    }
    Serial.println("Playing 440 Hz, then 880 Hz (1 s each, quiet)...");
    int16_t buf[2 * 256];
    for (int f : {440, 880}) {
        const int samples = 22050;
        for (int done = 0; done < samples; done += 256) {
            for (int i = 0; i < 256; i++) {
                float s = sinf(2.0f * PI * f * (done + i) / 22050.0f);
                int16_t v = (int16_t)(s * 3000);   // about -21 dB: enough to hear, easy on the supply
                buf[2 * i] = buf[2 * i + 1] = v;
            }
            size_t written;
            i2s_write(I2S_NUM_0, buf, sizeof(buf), &written, portMAX_DELAY);
        }
    }
    i2s_zero_dma_buffer(I2S_NUM_0);
    Serial.println("Done. Did you hear two notes, the second one higher?");
}

static void sd_test() {
    SD.end();
    sd_spi.end();
    sd_spi.begin(SD_SCK, SD_MISO, SD_MOSI, SD_CS);
    if (!SD.begin(SD_CS, sd_spi, 10000000)) {
        Serial.println("No card found. Check the card is in, and the SD wires (SCK 39, MISO 40, MOSI 47, CS 38, VCC 5 V).");
        return;
    }
    const char *types[] = {"none", "MMC", "SD", "SDHC", "unknown"};
    uint8_t t = SD.cardType();
    Serial.printf("Card: %s, %llu MB\n", types[t <= 4 ? t : 4], SD.cardSize() / (1024ULL * 1024ULL));
    File root = SD.open("/");
    int n = 0;
    for (File f = root.openNextFile(); f && n < 20; f = root.openNextFile(), n++)
        Serial.printf("  %s%s  %u bytes\n", f.name(), f.isDirectory() ? "/" : "", (unsigned)f.size());
    if (n == 0) Serial.println("  (no files)");
}

static void button_test() {
    Serial.println("Press each button; printing for 20 s...");
    bool last[sizeof(BUTTONS) / sizeof(BUTTONS[0])] = {};
    uint32_t end = millis() + 20000;
    while (millis() < end) {
        for (size_t i = 0; i < sizeof(BUTTONS) / sizeof(BUTTONS[0]); i++) {
            bool down = digitalRead(BUTTONS[i].pin) == LOW;
            if (down != last[i]) Serial.printf("  %-5s %s\n", BUTTONS[i].name, down ? "pressed" : "released");
            last[i] = down;
        }
        delay(10);
    }
    Serial.println("Done.");
}

static void display_test() {
    if (digitalRead(PPU_DET) == HIGH)
        Serial.println("Warning: IO2 reads 1 (two-chip mode). Put SW11 on single so U2 does not drive the display too.");
    digitalWrite(GATE_OE, LOW);   // open the gate: U1's pins 8-12 reach the display
    tft.init();
    tft.setRotation(0);
    const uint16_t colours[] = {TFT_RED, TFT_GREEN, TFT_BLUE, TFT_WHITE, TFT_BLACK};
    for (uint16_t c : colours) {
        tft.fillScreen(c);
        delay(400);
    }
    tft.setTextColor(TFT_WHITE, TFT_BLACK);
    tft.setTextSize(2);
    tft.drawString("EMU16", 30, 60);
    tft.setTextSize(1);
    tft.drawString("U1 through the gate", 8, 90);
    Serial.println("Screen should have shown red, green, blue, white, then 'EMU16' on black. Gate left open.");
}

static void mode_test() {
    pinMode(ROLE_STRAP, INPUT_PULLUP);
    delay(2);
    Serial.printf("IO2  PPU_DET = %d  (1 = U2 running, two-chip; 0 = SW11 on single or U2 absent)\n", digitalRead(PPU_DET));
    Serial.printf("IO41 role    = %d  (U1's socket: 1. A 0 here means this board sits where U2 goes.)\n", digitalRead(ROLE_STRAP));
}

static void battery_test() {
    uint32_t sum = 0;
    for (int i = 0; i < 32; i++) sum += analogReadMilliVolts(BAT_SENSE);
    Serial.printf("BAT+ = %.2f V (IO1 reads half of it)\n", sum / 32.0f / 1000.0f * 2.0f);
}

void setup() {
    Serial.begin(115200);
    digitalWrite(GATE_OE, HIGH);   // gate closed until the display test
    pinMode(GATE_OE, OUTPUT);
    pinMode(PPU_DET, INPUT);
    for (auto &b : BUTTONS) pinMode(b.pin, INPUT_PULLUP);
    analogSetPinAttenuation(BAT_SENSE, ADC_11db);
    delay(1000);
    menu();
}

void loop() {
    if (!Serial.available()) return;
    switch (Serial.read()) {
        case 't': tone_test(); break;
        case 's': sd_test(); break;
        case 'b': button_test(); break;
        case 'd': display_test(); break;
        case 'm': mode_test(); break;
        case 'v': battery_test(); break;
        case '\r': case '\n': case ' ': return;
        default: menu(); return;
    }
}
