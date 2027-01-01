"""What is particular to the repository under this CI: ci/project.json of the CI that judges, never of the tree under test.

Paths are relative to the repository. The Go module may sit in a subdirectory: its tools run there, with paths relative to it.
"""
import json
import os

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
with open(os.path.join(HERE, "ci", "project.json"), encoding="utf-8") as f:
    CONF = json.load(f)

GO_MODULE = CONF["go"]["module"]              # "." or the directory of go.mod
GO_PACKAGE = CONF["go"]["package"]            # the package of the tests and fuzz targets, from the module
GO_PATTERN = CONF["go"]["pattern"]            # every package, from the module
GO_PREFIX = "" if GO_MODULE == "." else GO_MODULE + "/"
GO_SOURCES = os.path.relpath("go", GO_MODULE)  # the Go sources, from the module
GO_INCLUDE = os.path.normpath(os.path.join(GO_SOURCES, "*.go"))


def go_dir(root):
    return os.path.normpath(os.path.join(root, GO_MODULE))
