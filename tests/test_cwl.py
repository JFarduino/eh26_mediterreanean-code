"""The CWL documents, the command line and the version numbers must describe the same thing.

A parameter is declared in four places: the run configuration, the options of `medicane`,
the inputs of the CWL tool and the inputs of the workflow. These tests fail when one of them
is changed without the others.
"""
import argparse
import tomllib
from pathlib import Path

import pytest
import yaml

from helpers import REPO
from medicane_ocean import __version__
from medicane_ocean.cli import build_parser

CWL = REPO / "cwl"
TOOLS = {"extract.cwl": "extract", "figures.cwl": "figures"}     # CWL tool -> medicane sub-command
# Options a tool deliberately does not expose: an earlier run cannot be passed to a workflow step.
NOT_EXPOSED = {"extract": {"--config"}, "figures": set()}


def load(name: str) -> dict:
    return yaml.safe_load((CWL / name).read_text(encoding="utf-8"))


def cli_options(command: str) -> dict:
    """Long option -> argparse action, for one `medicane` sub-command."""
    subcommands = next(a for a in build_parser()._actions if isinstance(a, argparse._SubParsersAction))
    actions = subcommands.choices[command]._option_string_actions
    return {option: action for option, action in actions.items() if option.startswith("--") and option != "--help"}


def cwl_type(declared) -> tuple:
    """(base type, is an array, choices) of a CWL input type; optionality is dropped."""
    if isinstance(declared, list):                       # ["null", <type>]
        declared = next(t for t in declared if t != "null")
    if isinstance(declared, dict):                       # enum
        return "enum", False, tuple(declared["symbols"])
    declared = declared.removesuffix("?")
    return declared.removesuffix("[]"), declared.endswith("[]"), None


def argparse_type(action: argparse.Action) -> tuple:
    """The same description for a command-line option."""
    if isinstance(action, argparse._StoreTrueAction):
        return "boolean", False, None
    if action.choices:
        return "enum", False, tuple(action.choices)
    base = {int: "int", float: "float", Path: "path", None: "string", str: "string"}[action.type]
    return base, action.nargs == "+", None


@pytest.mark.parametrize("document, command", TOOLS.items())
def test_tool_inputs_are_options_of_the_command_with_the_same_type(document, command):
    tool, options = load(document), cli_options(command)
    assert tool["baseCommand"] == ["medicane", command]
    for name, spec in tool["inputs"].items():
        option = spec["inputBinding"]["prefix"]
        assert option in options, f"{document}: input {name} uses {option}, which `medicane {command}` does not have"
        declared, expected = cwl_type(spec["type"]), argparse_type(options[option])
        if declared[0] in ("File", "Directory", "string"):       # a path or a name: text on the command line
            assert expected[0] in ("path", "string") and declared[1:] == expected[1:], f"{document}: input {name}"
        else:
            assert declared == expected, f"{document}: type of input {name}"


@pytest.mark.parametrize("document, command", TOOLS.items())
def test_every_option_of_the_command_is_exposed_or_fixed_by_the_tool(document, command):
    tool = load(document)
    exposed = {spec["inputBinding"]["prefix"] for spec in tool["inputs"].values()}
    fixed = {a for a in tool["arguments"] if str(a).startswith("--")}
    assert not exposed & fixed
    assert set(cli_options(command)) - exposed - fixed == NOT_EXPOSED[command]


def test_workflow_is_wired_to_inputs_and_outputs_that_exist():
    workflow = load("medicane-workflow.cwl")
    tools = {step: load(spec["run"]) for step, spec in workflow["steps"].items()}
    used = set()
    for step, spec in workflow["steps"].items():
        assert set(spec["out"]) <= set(tools[step]["outputs"])
        for target, source in spec["in"].items():
            assert target in tools[step]["inputs"], f"step {step}: the tool has no input {target}"
            if "/" in source:                            # output of another step
                upstream, output = source.split("/")
                assert output in tools[upstream]["outputs"]
                assert tools[upstream]["outputs"][output]["type"] == tools[step]["inputs"][target]["type"]
            else:                                        # input of the workflow, passed through unchanged
                used.add(source)
                assert cwl_type(workflow["inputs"][source]["type"]) == cwl_type(tools[step]["inputs"][target]["type"]), \
                    f"workflow input {source} and {step}/{target} have different types"
    assert used == set(workflow["inputs"]), "a workflow input is not connected to any step"
    for name, spec in workflow["outputs"].items():
        step, output = spec["outputSource"].split("/")
        assert output in tools[step]["outputs"], name


@pytest.mark.parametrize("job", sorted(p.name for p in (CWL / "jobs").glob("*.yml")))
def test_job_files_only_set_workflow_inputs_and_point_to_a_track(job):
    values = yaml.safe_load((CWL / "jobs" / job).read_text(encoding="utf-8"))
    assert set(values) <= set(load("medicane-workflow.cwl")["inputs"])
    assert values["track"]["class"] == "File"
    assert (CWL / "jobs" / values["track"]["path"]).is_file()


def test_one_version_everywhere():
    """The image the CWL tools ask for is the one the README and the CI build, tagged with the package version."""
    image = f"medicane-ocean:{__version__}"
    assert tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"] == __version__
    for document in TOOLS:
        assert load(document)["hints"]["DockerRequirement"]["dockerPull"] == image, document
    assert load("medicane-workflow.cwl")["s:softwareVersion"] == __version__
    ci = yaml.safe_load((REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))
    assert ci["env"]["IMAGE"] == image
    assert f"docker build -t {image} ." in (REPO / "README.md").read_text(encoding="utf-8")
