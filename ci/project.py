"""What is particular to the repository under this CI: ci/project.json of the CI that judges, never of the tree under test.

Paths are relative to the repository. The Go module may sit in a subdirectory: its tools run there, with paths relative to it.
"""
import contextlib
import json
import os
import re
import shutil
import tempfile

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
with open(os.path.join(HERE, "ci", "project.json"), encoding="utf-8") as f:
    CONF = json.load(f)

GO_MODULE = CONF["go"]["module"]              # "." or the directory of go.mod
GO_PACKAGE = CONF["go"]["package"]            # the package of the tests and fuzz targets, from the module
GO_PATTERN = CONF["go"]["pattern"]            # every package, from the module
GO_PREFIX = "" if GO_MODULE == "." else GO_MODULE + "/"
GO_SOURCES = os.path.relpath("go", GO_MODULE)  # the Go sources, from the module
ROOT_MODULE = CONF["go"].get("root_module", False)  # the tests read files beside the module: mutate with the repository as module
GO_INCLUDE = "go/*.go" if ROOT_MODULE else os.path.normpath(os.path.join(GO_SOURCES, "*.go"))
MUTANT_PREFIX = "" if ROOT_MODULE else GO_PREFIX     # what the paths of the mutants lack
MAY_SKIP = CONF["go"].get("may_skip", [])        # tests that skip without the inputs one of the declared checks gives them


@contextlib.contextmanager
def mutation_root(root):
    """The directory the Go mutants are listed and run from. With `root_module` it is a copy of the module and of what its tests
    read beside it, in which the repository is the module: the packages keep their import paths and the mutants their relative reads.
    """
    if not ROOT_MODULE:
        yield go_dir(root)
        return
    with tempfile.TemporaryDirectory() as made:
        for path in [GO_MODULE] + [p for p in CONF["data_paths"] if not p.startswith(GO_PREFIX)]:
            shutil.copytree(os.path.join(root, path), os.path.join(made, path))
        with open(os.path.join(made, GO_MODULE, "go.mod"), encoding="utf-8") as f:
            mod = re.sub(r"(?m)^(module \S+?)/%s$" % re.escape(GO_MODULE), r"\1", f.read())
        with open(os.path.join(made, "go.mod"), "w", encoding="utf-8") as f:
            f.write(mod)
        os.remove(os.path.join(made, GO_MODULE, "go.mod"))
        if os.path.exists(os.path.join(made, GO_MODULE, "go.sum")):
            os.rename(os.path.join(made, GO_MODULE, "go.sum"), os.path.join(made, "go.sum"))
        yield made


def go_dir(root):
    """The directory of the Go module in a checkout."""
    return os.path.normpath(os.path.join(root, GO_MODULE))
