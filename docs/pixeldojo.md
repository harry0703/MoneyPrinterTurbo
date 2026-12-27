# PixelDojo materials for MoneyPrinterTurbo

This standalone CLI uses MoneyPrinterTurbo's local material source. Run from the repository root in the MoneyPrinterTurbo Python environment with PIXELDOJO_API_KEY in the environment.

```sh
python -m scripts.pixeldojo --prompt "A sailboat at sunrise" --spend-credits
python -m scripts.pixeldojo --prompt "Wind fills the sails" --image frame.jpg --video --seconds 3 --spend-credits
python -m scripts.pixeldojo --resume job_example
```

Each generation spends credits. The prompt and any selected reference go to PixelDojo. Omit --video to generate a landscape still or edit a reference. Videos are 720p and 1–20 seconds. The command prints the job ID before polling. Use --resume to recover a completed job without paying again.

The file is saved in MoneyPrinterTurbo's storage/local_videos directory. Use the returned url path with its CLI, for example `python cli.py --video-subject "Sailing" --video-source local --video-materials "/absolute/path/to/file.mp4"`. The output object can also go in the video_materials array of a local batch task. Rendering may use other services configured in MoneyPrinterTurbo.

Run `python -m unittest test.services.test_pixeldojo_material` for offline checks.
