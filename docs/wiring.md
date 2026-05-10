# Hardware wiring — ESP32-S3-KORVO-2

## What's already on the board

| Function | Component | Notes |
|---|---|---|
| 2× digital MEMS mic | linear array, ~50mm pitch | far-field ready, no work needed |
| Audio ADC | ES7210 (4-channel) | reads both mics + AEC reference |
| Audio DAC | ES8311 | mono output to amp & headphone |
| Speaker amp | NS4150 | 3W class-D, drives 4-8 Ω speaker |
| 3.5mm headphone jack | shared DAC | useful for debugging without speaker |
| AUX-IN 3.5mm | line input | ignore for this project |
| 6 user buttons | REC / MUTE / PLAY / SET / VOL+ / VOL- | we'll use **REC** as PTT |
| Boot/Reset | EN + BOOT (GPIO0) | flashing only |

## Speaker hookup

Find the **2-pin white JST PH2.0 connector labelled `SPEAKER`** on the board (close to NS4150 amp chip).

```
      ┌───────────────┐
      │  SPEAKER  +  ─┼──── + speaker terminal
      │           ─  ─┼──── − speaker terminal
      └───────────────┘
       JST PH2.0 (2.0mm pitch, NOT 2.54)
```

**Pin polarity does not matter for sound** — class-D differential output is symmetric. Phase only matters when you have multiple speakers and want them in-phase.

### How to actually connect your speaker

If your speaker has bare wires:
- Easiest: buy a pre-crimped **JST PH2.0 2-pin pigtail** (~¥3 on Taobao), splice to speaker wires
- Or solder directly to the JST footprint on the board (irreversible, not recommended)
- Or use the 3.5mm headphone jack with a 3.5mm → speaker terminal cable for testing first

### Speaker spec sanity check

The NS4150 outputs ~3W @ 4 Ω, ~1.6W @ 8 Ω. **Use a 4-8 Ω, 3-5W speaker.**
- Too low impedance (<4Ω) → amp shutdown
- Too high (>16Ω) → very quiet
- A typical 4Ω 3W mini speaker (~50mm cone) works perfectly

## Power

For now, **only plug the `UART` USB-C port** into the PC (gives 5V + serial COM5).
If audio output cuts out or the chip browns out at high volume, additionally plug the `POWER` USB-C port into a 5V/2A wall adapter — UART USB alone may not have enough headroom for big speakers.

## Not connected

- AUX-IN — unused
- LCD connector — unused
- µSD slot — unused
- Camera connector — unused
