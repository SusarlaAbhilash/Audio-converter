# StudioVoice cinema export profiles

StudioVoice saves one export profile per long-form production. Final assembly applies it to both Conventional Cinema and AI Cinema.

## Canvas tiers

- 720p HD: 720-pixel vertical tier; 16:9 is 1280 × 720.
- 1080p Full HD: 1080-pixel vertical tier; 16:9 is 1920 × 1080.
- 2K DCI tier: keeps a 2048-pixel width. At 1.90:1 it uses the DCI 2K scope raster, 2048 × 1080; other ratios calculate an even-pixel custom height.
- QHD: 1440-pixel vertical tier; 16:9 is 2560 × 1440.
- 4K UHD: 2160-pixel vertical tier; 16:9 is 3840 × 2160.
- 4K DCI tier: keeps a 4096-pixel width. At 1.90:1 it uses the DCI 4K scope raster, 4096 × 2160; other ratios calculate an even-pixel custom height.

1.43:1 and 1.90:1 describe framing ratios. They do not imply IMAX camera capture, IMAX mastering or certification.

## Frame rate

24 FPS is the default. Existing Conventional and Wan shot paths render 24 FPS source clips. A 60 FPS export uses FFmpeg motion-compensated interpolation to estimate intermediate frames. Motion estimation can create artifacts and is not equivalent to natively captured 60 FPS footage.

## Fit and Fill

- Fit uses high-quality Lanczos scaling and padding. It preserves the whole source image and adds black bars where required.
- Fill scales to cover the canvas and centre-crops. It fills the frame but can remove important edge content.
- Neither mode stretches the image.

The current implementation does not perform subject-tracked smart reframing or generative outpainting. AI prompts are given the selected aspect ratio and a composition-safe-area instruction.

## Video encoding

H.264 uses libx264. H.265/HEVC uses libx265. Both produce yuv420p MP4 output. Upscaling changes the encoded dimensions but does not recreate original image detail. 4K and 60 FPS encoding can be CPU-intensive.

## Audio delivery

- Dual AC-3: AC-3 5.1 at 640 kbps plus AC-3 stereo at 224 kbps, both 48 kHz.
- Stereo AAC: one two-channel AAC track at 320 kbps and 48 kHz.
- AC-3 5.1: one six-channel AC-3 track at 640 kbps and 48 kHz.
- WAV master: stereo AAC MP4 plus a separate 24-bit PCM, 48 kHz, six-channel WAV master.

The existing spatial mixer creates channel-based 5.1 and stereo masters. This is not Dolby Atmos or a Dolby/IMAX certification claim.

## Cost controls

Only the selected final profile is rendered. Default: 720p, 24 FPS, 16:9, H.264 and stereo AAC 2.0. Dual AC-3 remains selectable. This feature does not provision GPU resources or start the stopped renderer VM.
