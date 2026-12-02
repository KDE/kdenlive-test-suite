# SPDX-FileCopyrightText: 2024 Julius Künzel <julius.kuenzel@kde.org>
# SPDX-License-Identifier: GPL-3.0-only OR LicenseRef-KDE-Accepted-GPL

import os
import subprocess
import tempfile
import wave
from pathlib import Path
from typing import Any, Type

import matplotlib.pyplot as plt
import matplotlib.ticker as ticker
import numpy as np
import numpy.typing as npt

from CompareResult import CompareResult, CompareResultStatus

ffmpegCommand = os.environ.get("TEST_FFMPEG_CMD", "ffmpeg").split()


def get_audio_data(fileName: str) -> tuple[npt.NDArray[Any], int, int, int]:
    with tempfile.TemporaryDirectory() as tmpdirname:
        wavFileName = convert_to_wav(fileName, tmpdirname)

        with wave.open(str(wavFileName), "rb") as wav_file:
            frames = wav_file.readframes(wav_file.getnframes())
            byted = wav_file.getsampwidth()

            dtype: Type[np.integer[Any]] = np.int8

            dtype = np.int8
            if byted == 1:
                dtype = np.int8
            elif byted == 2:
                dtype = np.int16
            elif byted == 4:
                dtype = np.int32
            elif byted == 8:
                dtype = np.int64

            return (
                np.frombuffer(frames, dtype=dtype),
                wav_file.getframerate(),
                byted,
                wav_file.getnchannels(),
            )


def convert_to_wav(sourceFile: str, taregetDir: str, target_rate: int = 44100) -> Path:
    stem = Path(sourceFile).stem
    targetFile = Path(taregetDir) / f"{stem}_{target_rate}Hz_converted.wav"
    cmd: list[str] = ffmpegCommand + [
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",  # overwrite output files
        "-i",
        str(sourceFile),
        "-ar",
        str(target_rate),
        str(targetFile),
        "-y",
    ]
    result = subprocess.run(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True
    )

    if result.returncode != 0:
        print(
            f"Converting to wav file with ffmpeg failed. Command:\n{cmd}\nOutput to stderr:\n{result.stderr}"
        )
        raise Exception("Converting to wav file with ffmpeg failed.")

    return targetFile


def save_audio_compare_img(
    refData: npt.NDArray[Any],
    resData: npt.NDArray[Any],
    sample_rate: int,
    fps: float,
    projectName: str,
) -> None:
    fig, (ax1, ax2, ax3) = plt.subplots(3, 1, sharex=True, figsize=(20, 6))

    ax1.plot(refData, linewidth=0.2)
    ax1.set_title("Reference")

    ax2.plot(refData - resData, linewidth=0.2, color="red")
    ax2.set_title("Difference")

    ax3.plot(resData, linewidth=0.2, color="orange")
    ax3.set_title("Render Result")

    def sample_to_frame(sample: int) -> int:
        return int(round(sample / sample_rate * fps))

    ax2.xaxis.set_major_locator(ticker.MaxNLocator(100, integer=True))
    ax2.xaxis.set_major_formatter(
        ticker.FuncFormatter(lambda sample, _: str(sample_to_frame(sample)))
    )

    ax3.set_xlabel(f"Frame (at {fps} fps)")
    fig.tight_layout()
    fig.savefig(f"tmp/{projectName}-audio-result.png", dpi=300)
    plt.close()


def audioCompare(
    referenceFile: str, lastRender: str, projectName: str, fps: float = 25.0
) -> CompareResult:
    try:
        data1, rate1, sampWidth1, ch1 = get_audio_data(referenceFile)
        data2, rate2, sampWidth2, ch2 = get_audio_data(lastRender)
    except Exception as err:
        res = CompareResult(CompareResultStatus.PROCESS_FAILURE)
        res.details = str(err)
        return res

    if rate1 != rate2:
        return CompareResult(
            CompareResultStatus.CONTENT_COMPARE_FAILURE,
            f"sample rate differes {rate1} vs. {rate2}",
        )

    # The samples are interleaved, so one video frame spans
    # rate / fps samples of each channel
    samples_per_frame = rate1 / fps

    num_frames = int(min(len(data1), len(data2)) // ch1 / samples_per_frame)

    firstFrame = -1
    errorArray: list[tuple[int, int]] = []
    firstErrorFrame = -1
    framesDuration = 0
    frame = 0

    for i in range(num_frames):
        start = round(i * samples_per_frame) * ch1
        end = round((i + 1) * samples_per_frame) * ch1

        # Count frames starting at 1 like the ffmpeg psnr filter does for video
        frame = i + 1

        # Use floats for the difference to avoid integer overflows
        window1 = data1[start:end].astype(np.float64)
        window2 = data2[start:end].astype(np.float64)

        rms_diff = np.sqrt(np.mean((window1 - window2) ** 2))

        if rms_diff > 0.2:
            if firstFrame < 0:
                firstFrame = frame

            if firstErrorFrame < 0:
                firstErrorFrame = frame
        else:
            if firstFrame >= 0:
                errorArray += [(firstFrame, frame)]
                firstFrame = -1

        framesDuration += 1

    if firstFrame >= 0:
        errorArray += [(firstFrame, frame)]

    errorMsg: list[str] = []
    if ch1 != ch2:
        errorMsg += [f"channel count differes: {ch1} vs. {ch2}"]

    if len(errorArray) > 0:
        save_audio_compare_img(data1, data2, rate1, fps, projectName)

    if len(errorArray) > 0 or len(errorMsg) > 0:
        errorMsg += [f"frame {firstErrorFrame}"]
        res = CompareResult(
            CompareResultStatus.CONTENT_COMPARE_FAILURE,
            ", ".join(errorMsg),
        )
        res.audioErrors = errorArray
        res.framesDuration = framesDuration

        return res

    else:
        # job succeded
        return CompareResult(CompareResultStatus.SUCCESS)
