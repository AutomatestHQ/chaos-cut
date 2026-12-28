# Inaudible audio watermark (optional): AudioSeal

- AudioSeal (Meta, `pip install audioseal`): code and model weights are MIT-licensed since 2024-04-02 (checked in its repository licence statement; re-read before adoption). Works at 16 kHz mono and 24 kHz.
- Status here: **not installed, not run, not adopted.** Nothing in the gate depends on it. The manifest has `ai.audio_watermark {method, licence, detected}`; when a method is named the gate requires the licence string, and a missing detect result is a WARN, a false one a FAIL.
- Use only on audio that is already AI-derived (voice clone, dub). Embed on the dub track before the final mux, then detect on the delivered file. A music bed and loudness mastering can weaken the mark, so detect after the master.
- Owner decision needed before use: adopt or not, because it adds a GPU or CPU step on the GPU workstation.
