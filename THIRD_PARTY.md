# Third party code

## OpenUltron (Apache-2.0)

`halo/pilot.py` and `halo/desktop.py` started as OpenUltron's `pilot_mode.py` and `desktop_control.py` and were changed heavily. License: [LICENSE](LICENSE). Its notice: [NOTICE-OpenUltron](NOTICE-OpenUltron). (That notice also names a head model and a voice model. Neither is in this repo.)

## Freefall (MIT)

https://github.com/walidboulanouar/freefall - the stop switch (`halo/killswitch.py`), the way of streaming commands line by line, and parts of the pointer (`cursor_mac/`).

```
MIT License

Copyright (c) 2026 Freefall contributors

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## Only with the optional voice

Nothing here is in this repo. `pip install -e '.[voice]'` and the first `halo talk` download it to your Mac, each under its own license:

- Kokoro-82M voice (Apache-2.0), run by kokoro-onnx (MIT), which uses phonemizer and espeak-ng (GPL-3.0)
- faster-whisper (MIT) with OpenAI's Whisper small.en weights (MIT)
- WebRTC echo remover through livekit (Apache-2.0)
- sounddevice (MIT)

## WeSpeaker ResNet34 (voice lock, downloaded on first use)

Model `voxceleb_resnet34_LM.onnx` from https://huggingface.co/Wespeaker/wespeaker-voxceleb-resnet34-LM,
trained on VoxCeleb, licensed CC BY 4.0. Only downloaded when you run `halo talk --learn-voice`.
