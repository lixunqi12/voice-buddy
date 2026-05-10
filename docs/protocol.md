# Wire protocol — KORVO ↔ PC bridge

Single WebSocket per device. Mixed text (control) + binary (audio) frames.

## Audio formats

- **Uplink (KORVO → PC)**: raw PCM, **16 kHz, 16-bit signed LE, mono**. Frame size flexible (recommended 20 ms = 640 bytes).
- **Downlink (PC → KORVO)**: **MP3** stream, ~32 kbps mono is fine. KORVO decodes via ESP-ADF `mp3_decoder` and pushes to I2S out.

## Control messages (JSON over text frames)

### Client → Server

```json
{"type": "hello", "device_id": "korvo-01", "fw": "0.1.0"}
{"type": "ptt_start"}              // user pressed BOOT button
{"type": "ptt_end"}                // user released — server kicks pipeline
{"type": "ping"}                   // keep-alive
{"type": "cancel"}                 // abort current playback (e.g., new PTT)
```

### Server → Client

```json
{"type": "ack"}                                    // got hello
{"type": "stt_partial", "text": "今天天气..."}     // optional, while transcribing
{"type": "stt_final", "text": "今天天气怎么样"}
{"type": "thinking"}                                // sent before Claude call
{"type": "speaking_start", "mime": "audio/mpeg"}   // MP3 binary frames follow
{"type": "speaking_end"}
{"type": "error", "stage": "stt|llm|tts", "msg": "..."}
{"type": "pong"}
```

## Flow

```
KORVO → {hello}
PC    → {ack}
... idle ...
KORVO → {ptt_start}
KORVO → <PCM binary> <PCM binary> ...
KORVO → {ptt_end}
PC    → {stt_final}
PC    → {thinking}
PC    → {speaking_start}
PC    → <MP3 binary> <MP3 binary> ...
PC    → {speaking_end}
```
