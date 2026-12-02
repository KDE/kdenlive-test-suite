#!/usr/bin/env python3

# SPDX-FileCopyrightText: 2023 Jean-Baptiste Mardelle <jb@kdenlive.org>
# SPDX-FileCopyrightText: 2024 Julius Künzel <julius.kuenzel@kde.org>
# SPDX-License-Identifier: GPL-3.0-only OR LicenseRef-KDE-Accepted-GPL


import argparse
import os
import re
import subprocess
import sys
import webbrowser
from pathlib import Path

import yaml

from audioCompare import audioCompare
from CompareResult import CompareResult, CompareResultStatus
from Config import ProjectConfig
from Metadata import Metadata, compareMetadata
from pnsr import pnsrCompare

# from compare_renders import compareRenders
from RenderProject import RenderProject
from ResultSummary import ResultSummary
from SetupReport import SetupReport, compareSetup

# assign directory
projectFolder = "projects"
tmpFolder = os.path.join(".", "tmp")
outFolder = os.path.join(".", "renders")
refFolder = os.path.abspath("reference")

parser = argparse.ArgumentParser(
    description="Tooling for testing Kdenlive render functionality"
)

parser.add_argument("kdenlive_exec", nargs="?", default="kdenlive")
parser.add_argument(
    "-c",
    "--check-only",
    action="store_true",
    help="Skip rendering, only compare results",
)
parser.add_argument(
    "-R",
    "--regex-filter",
    help="Regular expression to filter test names. Only tests matching the expression will be executed.",
)

args = parser.parse_args()


def setupFileStructure() -> bool:
    for folder in [tmpFolder, outFolder]:
        if not os.path.isdir(folder):
            os.mkdir(folder)

    if len(os.listdir(outFolder)) > 0 and not args.check_only:
        # If renders folder is not empty, ask if ok the clear it
        answer = input(
            "Render folder is not empty, files will be overwritten. Continue [Y/n] ?"
        )
        if not answer.lower() in ["y", "yes", ""]:
            # Abort
            return False

    return True


def renderKdenliveProject(project: RenderProject) -> None:
    outputFile = os.path.join(outFolder, project.renderFilename)

    # ensure destination render does not exists
    if os.path.isfile(outputFile):
        # delete previous render
        print(f"Clearing previous render: {outputFile}")
        os.remove(outputFile)

    print(
        f"Processing project: {project!s} to destination: {outputFile}",
        flush=True,
    )

    cmd = args.kdenlive_exec.split()
    cmd += ["--mlt-log", "debug"]
    cmd += ["--render", str(project.projectPath)]

    if project.propRenderProfile:
        cmd += ["--render-preset", project.propRenderProfile]
    cmd += [outputFile]

    print("Starting command: ", cmd, flush=True)

    result = subprocess.run(cmd, capture_output=True, text=True)

    project.renderLog = result.stdout
    project.renderErrorLog = result.stderr

    if result.returncode != 0:
        print(result.stdout)
        print(result.stderr)

    print(
        f"Rendering project: {project!s}... DONE, return code {result.returncode}",
        flush=True,
    )


def openWebBrowser(filename: str) -> None:
    try:
        webbrowser.get("firefox").open(filename)
    except webbrowser.Error:
        print(f"Could not start Firefox... please open the {filename} file manually")


def compareRenders(
    projects: list[RenderProject],
) -> list[tuple[RenderProject, CompareResult]]:
    results: list[tuple[RenderProject, CompareResult]] = []
    for ix, project in enumerate(projects):
        refFilePath = os.path.join(refFolder, project.renderFilename)

        # checking if it is a file
        if not os.path.isfile(refFilePath):
            results += [(project, CompareResult(CompareResultStatus.MISSING_REFERENCE))]
            continue

        # ensure destination render exists
        print(
            f"CHECKING FILE [{ix + 1}/{len(projects)}]: {project.renderFilename}, ref: {refFilePath}",
            flush=True,
        )
        renderPath = os.path.join(outFolder, project.renderFilename)
        if not os.path.isfile(renderPath):
            results += [(project, CompareResult(CompareResultStatus.MISSING_RENDER))]
            continue

        try:
            refMetadata = Metadata(refFilePath)
        except Exception as err:
            res = CompareResult(
                CompareResultStatus.PROCESS_FAILURE,
                "Failed to read metadata of reference",
            )
            res.details = str(err)
            results += [(project, res)]
            continue

        try:
            renderMetadata = Metadata(f"renders/{project.renderFilename}")
        except Exception as err:
            res = CompareResult(
                CompareResultStatus.PROCESS_FAILURE,
                "Failed to read metadata of render result",
            )
            res.details = str(err)
            results += [(project, res)]
            continue

        compareResult = compareMetadata(refMetadata, renderMetadata)

        if len(refMetadata.videoStreams) > 0:
            videoCompareResult = pnsrCompare(
                refFilePath, f"renders/{project.renderFilename}"
            )
            compareResult += videoCompareResult

        if len(refMetadata.audioStreams) > 0:
            audioCompareResult = audioCompare(
                refFilePath,
                f"renders/{project.renderFilename}",
                project.name,
                project.propFps,
            )
            compareResult += audioCompareResult

        results += [(project, compareResult)]

    return results


# ensure the folders exist
if not setupFileStructure():
    sys.exit()

setupReportFile = Path("setup-report.json")

# Get Kdenlive version info
if setupReportFile.exists():
    os.remove(setupReportFile)

cmd = args.kdenlive_exec.split()
cmd += ["--help"]
result = subprocess.run(cmd, capture_output=True, text=True)
if "--setup-report" in result.stdout:
    cmd = args.kdenlive_exec.split()
    cmd += ["--setup-report"]
    cmd += [setupReportFile]
    result = subprocess.run(cmd, capture_output=True, text=True)

refReport = SetupReport(os.path.join(refFolder, "setup-report.json"))
report = SetupReport(str(setupReportFile))

setupRes = compareSetup(refReport, report, args.regex_filter)

# Render projects and compare them
projectsConfig: list[ProjectConfig]

with open(Path(projectFolder) / "projects.yaml", "r") as file:
    projectsConfig = yaml.safe_load(file)

projects = []

projectsRes: list[tuple[RenderProject, CompareResult]] = []

for item in projectsConfig:
    project = RenderProject(item, Path(projectFolder))

    if args.regex_filter and not re.search(args.regex_filter, str(project.projectPath)):
        projectsRes += [
            (
                project,
                CompareResult(CompareResultStatus.SKIPPED, "Excluded by regex filter"),
            )
        ]
        continue

    if not project.areDependenciesSatisfied(report):
        projectsRes += [
            (
                project,
                CompareResult(
                    CompareResultStatus.SKIPPED, "Dependencies not satisfied"
                ),
            )
        ]
        continue

    if project.propFps > 0:
        if not args.check_only:
            renderKdenliveProject(project)
        projects += [project]

projects = [i for i in sorted(projects, key=lambda p: str(p.projectPath))]

projectsRes = compareRenders(projects) + projectsRes

summary = ResultSummary(report, setupRes, projectsRes, outFolder, refFolder)

summary.saveHtmlToFile(Path("result.html"))
summary.saveJUnitToFile(Path("JUnitRenderTestResults.xml"))

print(summary)

openWebBrowser("result.html")

# Compare the results with the references
if not summary.successful:
    sys.exit("Job failed")
else:
    print("JOB SUCCESSFUL", flush=True)
