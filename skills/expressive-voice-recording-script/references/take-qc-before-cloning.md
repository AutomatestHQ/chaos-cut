# QC of a delivered recording before it goes to any cloner (Orchestrator addition)

Section added by Orchestrator on 2026-12-11; extends `../SKILL.md` ("After the recording"). Measured on a real take (mono 48 kHz 24-bit, about 174 s) with ffmpeg (ebur128, astats, volumedetect, silencedetect) and Python; the original file was checksummed before and after and not modified.

## Checks and thresholds
| Check | Pass rule |
| :--- | :--- |
| Format | mono WAV, 48 kHz, 24-bit |
| Sample peak | -12 to -6 dBFS |
| True peak | at or below -3 dBTP (cloning services' usual ceiling) |
| Clipping | no samples at or near full scale (count them; a short run near the peak is not ADC clipping) |
| RMS | -23 to -18 dBFS overall (report speech-gated RMS for context) |
| Mid-take silences | none of 2 s or more |
| Edge silences | lead-in and tail at most 2 s each |
| 50 Hz mains hum, hiss, DC offset | none audible / negligible (check lead-in PSD) |
| Repeats | self-similarity of 3 s windows: no repeated reads unless the script asked for several takes |
| Script match | ASR with word times, two independent passes, against the digit-normalised script; list every wording deviation |

## What a real take failed on
Sample peak -3.0 dBFS (too hot against the -6 limit; a post-record peak-normalise is the likely cause but unproven), true peak 0.7 dB over a -3 dBTP ceiling, an 11.3 s room-tone lead-in and a 5.8 s tail, and one continuous take instead of the five requested. Passed: no clipping, longest mid-take pause 1.68 s, no hum or hiss, pace about 135 wpm. Two small wording deviations (an article swapped) were kept as spoken.

## Rule
Report failures plainly, trim the edges, and keep what was actually said where it differs from the script. Do not send a failing take to a cloner without telling the owner.
