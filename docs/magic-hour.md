# Magic Hour materials for MoneyPrinterTurbo

This command makes one image or video clip with [Magic Hour](https://magichour.ai) and saves it for MoneyPrinterTurbo's local material source. Run it from the repository root in the MoneyPrinterTurbo Python environment, with `MAGIC_HOUR_API_KEY` in the environment. Create a key at [magichour.ai/developer](https://magichour.ai/developer).

```sh
python -m scripts.magic_hour --prompt "A sailboat at sunrise" --spend-credits
python -m scripts.magic_hour --prompt "A sailboat at sunrise" --video --seconds 5 --spend-credits
python -m scripts.magic_hour --prompt "Wind fills the sails" --image frame.jpg --video --spend-credits
python -m scripts.magic_hour --resume PROJECT_ID --video
```

Each generation spends Magic Hour credits, and longer clips cost more. The prompt and any reference image go to Magic Hour. Output is 9:16 unless you pass `--aspect 16:9` or `--aspect 1:1`; an animated image keeps its own shape. The command prints the project ID and the credits used before it waits for the result. If it stops early, use `--resume` to fetch the same result without paying again. Add `--video` when the project is a clip.

The file is saved in MoneyPrinterTurbo's `storage/local_videos` directory. Pass the printed `url` to the CLI, for example `python cli.py --video-subject "Sailing" --video-source local --video-materials "/absolute/path/to/file.mp4"`. The printed object can also go in the `video_materials` array of a local batch task. Rendering may use other services set up in MoneyPrinterTurbo.

Model and duration limits are in the [Magic Hour API reference](https://docs.magichour.ai/api-reference/video-projects/text-to-video).
