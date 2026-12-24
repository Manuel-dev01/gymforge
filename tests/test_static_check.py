import sys
import textwrap
import types
from pathlib import Path

import pytest

from gymforge.ep import static_check as sc
from gymforge.ep.loader import load_dir
from gymforge.ep.spec import MAX_PACKAGE_BYTES, Manifest, Package
from gymforge.ep.static_check import static_check

MANIFEST = Manifest("test-env", "0.1.0", ("test",), "unique", 2, "MIT", "d")
STUBS = """
def generate(seed, level): return {"prompt": "", "meta": {}}
def verify(task, response): return 0.0
def solve(task): return ""
"""


def check(source, stubs=STUBS):
    source = textwrap.dedent(source) + stubs
    return static_check(Package(MANIFEST, {"env.py": source.encode(), "gymforge.toml": b""}))


BANNED = {
    # imports
    "import os": "import_banned:os",
    "import os.path as p": "import_banned:os",
    "from os import environ": "import_banned:os",
    "import math, sys": "import_banned:sys",
    "def f():\n    import socket": "import_banned:socket",
    "import importlib": "import_banned:importlib",
    "import builtins": "import_banned:builtins",
    "import subprocess": "import_banned:subprocess",
    "import ctypes": "import_banned:ctypes",
    "import pickle": "import_banned:pickle",
    "import inspect": "import_banned:inspect",
    "import threading": "import_banned:threading",
    "import scipy": "import_banned:scipy",
    "import json.decoder": "import_banned:json.decoder",
    "import numpy.ctypeslib": "import_banned:numpy.ctypeslib",
    "import numpy.f2py": "import_banned:numpy.f2py",
    "import numpy.testing": "import_banned:numpy.testing",
    "from sympy.parsing.sympy_parser import parse_expr": "import_banned:sympy.parsing.sympy_parser",
    "from sympy.utilities.lambdify import lambdify": "import_banned:sympy.utilities.lambdify",
    "import networkx.utils": "import_banned:networkx.utils",
    "import networkx.readwrite": "import_banned:networkx.readwrite",
    "from . import x": "import_relative:.",
    "from ..os import x": "import_relative:..os",
    "from math import *": "import_star:math",
    "import math as m\nimport random as m": "import_rebound:m",
    # builtins
    **{f"{name}": f"name_banned:{name}" for name in sorted(sc.BANNED_NAMES)},
    "x = eval": "name_banned:eval",
    "def eval(): pass": "name_banned:eval",
    "f = lambda open: open": "name_banned:open",
    "@eval\n@input\nclass X: pass": "name_banned:eval",
    "ｅｖａｌ('1')": "name_banned:eval",  # identifiers are NFKC-normalised
    "__import__('os')": "name_banned:__import__",
    "__builtins__": "dunder_banned:__builtins__",
    "global __builtins__": "dunder_banned:__builtins__",
    "__loader__": "dunder_banned:__loader__",
    # reflection
    "().__class__": "dunder_banned:__class__",
    "object.__subclasses__()": "dunder_banned:__subclasses__",
    "(lambda: 0).__globals__": "dunder_banned:__globals__",
    "len.__self__": "dunder_banned:__self__",
    "object.__getattribute__": "dunder_banned:__getattribute__",
    "class A:\n    __match_args__ = ('x',)": "dunder_banned:__match_args__",
    "class A:\n    def __getattr__(self, n): pass": "dunder_banned:__getattr__",
    "class A:\n    def __reduce_ex__(self, p): pass": "dunder_banned:__reduce_ex__",
    "class A:\n    def __instancecheck__(self, o): pass": "dunder_banned:__instancecheck__",
    "def f(x):\n    match x:\n        case object(__globals__=g): return g": "dunder_banned:__globals__",
    "def f(x):\n    match x:\n        case object(gi_frame=g): return g": "attribute_banned:gi_frame",
    "(i for i in ()).gi_frame": "attribute_banned:gi_frame",
    "x.f_globals": "attribute_banned:f_globals",
    "x.f_builtins": "attribute_banned:f_builtins",
    "x.tb_frame": "attribute_banned:tb_frame",
    "int.mro()": "attribute_banned:mro",
    "type('X', (), {})": "name_banned:type",
    "T = type": "name_banned:type",
    "T = type(int)": "name_banned:type",
    "type(type(1))('X', (), {})": "name_banned:type",
    "class M(type): pass": "name_banned:type",
    "class A(metaclass=B): pass": "metaclass_banned:A",
    "class A(**kw): pass": "metaclass_banned:A",
    "@(lambda c: c)\nclass A: pass": "class_decorator_banned:A",
    # modules re-exported by modules
    "import random\nrandom._os": "attribute_banned:random._os",
    "from random import _os": "attribute_banned:random._os",
    "import re\nre.sys": "attribute_banned:re.sys",
    "import re\nre._compiler": "attribute_banned:re._compiler",
    "import enum\nenum.bltns": "attribute_banned:enum.bltns",
    "from enum import bltns as b": "attribute_banned:enum.bltns",
    "import statistics\nstatistics.sys": "attribute_banned:statistics.sys",
    "import json\njson.codecs": "attribute_banned:json.codecs",
    "import json\njson.decoder.scanner": "attribute_banned:json.decoder",
    "import dataclasses\ndataclasses.inspect": "attribute_banned:dataclasses.inspect",
    "import collections\ncollections._sys": "attribute_banned:collections._sys",
    "import numpy as np\nnp.linalg.os": "attribute_banned:numpy.linalg.os",
    "import networkx as nx\nnx.algorithms.dag.nx.os": "attribute_banned:os",
    "x.sys": "attribute_banned:sys",
    "x._os": "attribute_banned:_os",
    # modules as values would defeat the checks above
    "import re\nm = re\nm.sys": "module_escape:re",
    "import sympy.simplify as s\nf(s)": "module_escape:sympy.simplify",
    "import re\nf(re)": "module_escape:re",
    "import numpy as np\nr = np.random": "module_escape:numpy.random",
    "import math\nmath = 3": "module_rebound:math",
    "import math\ndef f(math): pass": "module_rebound:math",
    # attribute access by string
    "import operator\noperator.attrgetter('x')": "attribute_banned:operator.attrgetter",
    "from operator import methodcaller": "attribute_banned:operator.methodcaller",
    "import string\nstring.Formatter()": "attribute_banned:string.Formatter",
    "x.get_field('a', 1, 2)": "attribute_banned:get_field",
    "import functools\nfunctools.update_wrapper": "attribute_banned:functools.update_wrapper",
    "import functools\nfunctools.wraps(f, assigned=('x',))": "call_banned:functools.wraps",
    "from functools import wraps\nw = wraps": "call_banned:functools.wraps",
    "'{0.__class__}'.format(1)": "string_dunder:__class__",
    "'{0._x}'.format(1)": "format_traversal",
    "'{a[_x]}'.format(1)": "format_traversal",
    "x = b'__globals__'": "string_dunder:__globals__",
    # code built from strings
    "from functools import singledispatch": "attribute_banned:functools.singledispatch",
    "from typing import get_type_hints": "attribute_banned:typing.get_type_hints",
    "from typing import ForwardRef": "attribute_banned:typing.ForwardRef",
    "from typing import TypedDict\nT = TypedDict('T', {})": "call_banned:typing.TypedDict",
    "from dataclasses import make_dataclass": "attribute_banned:dataclasses.make_dataclass",
    "from dataclasses import dataclass\ndataclass(X)": "call_banned:dataclasses.dataclass",
    "from dataclasses import dataclass\nd = dataclass": "call_banned:dataclasses.dataclass",
    "from enum import Enum\nE = Enum('E', {})": "call_banned:enum.Enum",
    "from enum import EnumType": "attribute_banned:enum.EnumType",
    # library evaluation and I/O
    "import sympy\nsympy.sympify('1')": "attribute_banned:sympy.sympify",
    "from sympy import parse_expr": "attribute_banned:sympy.parse_expr",
    "import sympy as sp\nsp.lambdify": "attribute_banned:sympy.lambdify",
    "from sympy.core.sympify import sympify": "attribute_banned:sympy.core.sympify.sympify",
    "import sympy\nsympy.simplify(f'{x}+1')": "sympy_eval:sympy.simplify",
    "import sympy\nsympy.S('f(1)')": "sympy_eval:sympy.S",
    "from sympy import expand\nexpand('a' + x)": "sympy_eval:sympy.expand",
    "import numpy as np\nnp.load('x')": "attribute_banned:numpy.load",
    "import numpy as np\nnp.memmap": "attribute_banned:numpy.memmap",
    "import numpy as np\nnp.ctypeslib": "attribute_banned:numpy.ctypeslib",
    "import numpy as np\nnp.lib.stride_tricks": "attribute_banned:numpy.lib",
    "from numpy import genfromtxt": "attribute_banned:numpy.genfromtxt",
    "x.tofile('f')": "attribute_banned:tofile",
    "x.ctypes": "attribute_banned:ctypes",
    "import networkx as nx\nnx.read_gml('x')": "attribute_banned:networkx.read_gml",
    "import networkx as nx\nnx.write_gml(g, 'x')": "attribute_banned:networkx.write_gml",
    "import networkx as nx\nnx.utils": "attribute_banned:networkx.utils",
    "import json\njson.load(f)": "attribute_banned:json.load",
    "import hashlib\nhashlib.file_digest": "attribute_banned:hashlib.file_digest",
    # nondeterminism
    "import time": "import_banned:time",
    "import secrets": "import_banned:secrets",
    "import uuid": "import_banned:uuid",
    "import random\nrandom.random()": "nondeterministic:random.random",
    "import random\nrandom.seed(1)": "nondeterministic:random.seed",
    "from random import randint": "nondeterministic:random.randint",
    "from random import SystemRandom": "nondeterministic:random.SystemRandom",
    "import random\nrandom.Random()": "nondeterministic:random.Random",
    "from random import Random\nRandom(None)": "nondeterministic:random.Random",
    "import numpy as np\nnp.random.rand()": "nondeterministic:numpy.random.rand",
    "import numpy as np\nnp.random.seed(1)": "nondeterministic:numpy.random.seed",
    "import numpy as np\nnp.random.default_rng()": "nondeterministic:numpy.random.default_rng",
    "from numpy.random import default_rng\ndefault_rng(seed=None)": "nondeterministic:numpy.random.default_rng",
    "import networkx as nx\nnx.gnp_random_graph(5, 0.5)": "nondeterministic:networkx.gnp_random_graph",
    "import networkx as nx\nnx.barabasi_albert_graph(5, 2, seed=None)": "nondeterministic:networkx.barabasi_albert_graph",
    "import sympy\nsympy.randprime(1, 9)": "nondeterministic:sympy.randprime",
    "import datetime\ndatetime.datetime.now()": "nondeterministic:datetime.now",
    "from datetime import date\ndate.today()": "nondeterministic:datetime.today",
    "rng.seed()": "nondeterministic:seed",
    "id(x)": "nondeterministic:id",
    "hash('x')": "nondeterministic:hash",
}


@pytest.mark.parametrize("source, reason", BANNED.items(), ids=lambda s: s.replace("\n", ";")[:60])
def test_banned(source, reason):
    assert reason in check(source)


def test_response_must_not_reach_sympy_evaluation():
    source = """
    import sympy
    def generate(seed, level): return {"prompt": "", "meta": {}}
    def verify(task, answer): return float(sympy.simplify(answer) == 0)
    def solve(task): return ""
    """
    assert check(source, "") == ["sympy_eval:sympy.simplify"]
    assert check(source.replace("sympy.simplify", "sympy.Rational"), "") == []


ALLOWED = [
    "import math, itertools, functools, collections, heapq, bisect, json, re, string, copy",
    "from __future__ import annotations",
    "from collections.abc import Mapping\nfrom collections import deque, Counter, defaultdict, namedtuple",
    "import random\ndef f(seed: int) -> random.Random: return random.Random(f'{seed}:1')",
    "import re\nP = re.compile(r'\\d+', re.IGNORECASE)\nx = P.fullmatch('1')",
    "import json\ntry: json.loads('{')\nexcept json.JSONDecodeError: pass",
    "from dataclasses import dataclass, field\n@dataclass(frozen=True, order=True)\nclass A:\n    x: int = field(default=1)",
    "import dataclasses\n@dataclasses.dataclass\nclass A:\n    x: int = 1",
    "import enum\nclass C(enum.Enum):\n    RED = enum.auto()\nC('x'); C.RED.name",
    "from typing import NamedTuple, TypedDict, Any\nclass M(TypedDict, total=False):\n    a: Any\nclass P(NamedTuple):\n    x: int",
    "from functools import lru_cache, wraps, reduce, cmp_to_key\n@lru_cache(maxsize=None)\ndef f(n): return n",
    "from functools import wraps\ndef d(f):\n    @wraps(f)\n    def g(*a, **k): return f(*a, **k)\n    return g",
    "class V:\n    __slots__ = ('_x',)\n    def __init__(self, x): self._x = x\n    def __eq__(self, o): return type(self) is type(o) and self._x == o._x\n    def __hash__(self): return hash((self._x,))",
    "class B(dict):\n    def __init__(self): super().__init__()\n    def __missing__(self, k): return 0",
    "x = type(1).__name__; y = type(1) in (int, float); z = f'{type(1)}'",
    "T = 'Hello {name}, {0} {x[a]} {y:>5}'\ns = T.format(1, name='a', x={'a': 1}, y=2)",
    "s = 'fill in the ____ and {_blank}; def __init__(self)'",
    "id = 3\nprint(id)",
    "if __name__ == '__main__':\n    print(solve({}))",
    "class Sim:\n    def __init__(self): self.now = 0; self.system = []; self.state = 1",
    "import numpy as np\nrng = np.random.default_rng(3)\na = rng.integers(0, 9, size=(3, 3))\nd = np.linalg.det(a) + np.trace(a) + np.float64(1)",
    "import numpy.linalg as la\nfrom numpy.polynomial import Polynomial\nla.solve([[1.0]], [1.0])",
    "import sympy as sp\nx, y = sp.symbols('x y')\ne = sp.simplify(sp.sin(x)**2 + sp.cos(x)**2)\nsp.solve(sp.Eq(x**2, sp.Integer(4)), x); sp.S.Half; sp.S(1)/2; sp.latex(e); sp.expand('x**2 + 1')",
    "from sympy import Symbol, Rational, Poly, factorint, primerange, Matrix, diff, integrate\nfrom sympy.ntheory import isprime\nfrom sympy.abc import a, b\nPoly(a**2 + 1, a); Rational('1/3'); diff(a**2, a)",
    "import networkx as nx\nG = nx.gnp_random_graph(9, 0.4, seed=3)\nnx.shortest_path_length(G, 0, 1, weight='w'); nx.algorithms.dag.is_directed_acyclic_graph(G); nx.community.louvain_communities(G, seed=1)",
    "from networkx.algorithms.flow import maximum_flow\nfrom networkx.algorithms import bipartite\nbipartite.is_bipartite(1)",
    "from datetime import date, timedelta\nd = date(2024, 1, 1) + timedelta(days=3); d.isoformat(); d.strftime('%A')",
    "import hashlib\nhashlib.sha256(b'x').hexdigest()",
    "from fractions import Fraction\nfrom decimal import Decimal, getcontext\nimport statistics\nstatistics.mean([1, 2])",
    "def f(x):\n    match x:\n        case {'k': v}: return v\n        case [a, *rest]: return rest\n        case int(real=r): return r",
]


@pytest.mark.parametrize("source", ALLOWED, ids=lambda s: s.replace("\n", ";")[:60])
def test_ordinary_code_passes(source):
    assert check(source) == []


def test_fixture_passes():
    assert static_check(load_dir(Path(__file__).parent / "fixtures" / "minimal")) == []


# -- functions --


@pytest.mark.parametrize(
    "source, reasons",
    [
        ("", ["missing_function:generate", "missing_function:solve", "missing_function:verify"]),
        (STUBS.replace("def verify", "def check"), ["missing_function:verify"]),
        (STUBS.replace("def verify", "async def verify"), ["missing_function:verify"]),
        (STUBS.replace('def solve(task): return ""', 'solve = lambda task: ""'), ["missing_function:solve"]),
        (STUBS.replace("(task, response)", "(task)"), ["bad_signature:verify"]),
        (STUBS.replace("(task, response)", "(task, response, extra)"), ["bad_signature:verify"]),
        (STUBS.replace("(task, response)", "(task, response, *, k)"), ["bad_signature:verify"]),
        (STUBS.replace("(task, response)", "(task, response, extra=1, *, k=2)"), []),
        (STUBS.replace("(task, response)", "(*args)"), []),
        (STUBS + "verify = solve\n", ["redefined_function:verify"]),
        (STUBS + "def verify(a, b): return 1.0\n", ["redefined_function:verify"]),
        (STUBS + "if 1:\n    def verify(a, b): return 1.0\n", ["redefined_function:verify"]),
        (STUBS + "def f():\n    global verify\n    verify = 1\n", ["redefined_function:verify"]),
        ("from sympy import solve\n" + STUBS, ["redefined_function:solve"]),
        ("def f():\n    from sympy import solve\n" + STUBS, []),
        (STUBS.replace("def solve", "@staticmethod\ndef solve"), ["decorated_function:solve"]),
    ],
)
def test_functions(source, reasons):
    assert check(source, "") == reasons


# -- whole-file problems --


def raw(data):
    return static_check(Package(MANIFEST, {"env.py": data, "gymforge.toml": b""}))


def test_whole_file_problems():
    assert raw(b"def f(:") == ["syntax_error"]
    assert raw(b"x = 1\0") == ["syntax_error"]
    assert raw(b"\xef\xbb\xbfx = 1") == ["syntax_error"]
    assert raw(b"\xff") == ["not_utf8"]
    assert raw(b"#" * (MAX_PACKAGE_BYTES + 1)) == ["package_too_large"]
    assert "encoding_cookie" in raw(b"#!/x\n# -*- coding: utf-7 -*-\n" + STUBS.encode())
    assert raw(b"# -*- coding: utf-8 -*-\n" + STUBS.encode()) == []


@pytest.mark.parametrize(
    "bomb",
    ["(" * 90_000, "-" * 150_000 + "1", "x" + ".a" * 80_000, "x = " + "[" * 150 + "]" * 150 + "\n", "9" * 5000,
     "a" + "+a" * 90_000, "f" + "()" * 90_000, "if 1:\n x\n" + "elif 1:\n x\n" * 15_000, "not " * 40_000 + "1"],
    ids=lambda b: b[:8],
)  # fmt: skip
def test_parser_bombs_return_reasons(bomb):
    assert isinstance(raw(bomb.encode()), list)


def test_no_code_is_executed_and_output_is_stable(capsys):
    source = "print('ran')\nraise SystemExit\nimport os, sys\neval\n"
    first = check(source)
    assert first == check(source) == sorted(set(first)) == ["import_banned:os", "import_banned:sys", "name_banned:eval"]
    assert capsys.readouterr().out == ""


# -- completeness against the installed libraries --


def test_no_library_attribute_leads_to_a_dangerous_module():
    """However deep an attribute chain goes, the step onto os, sys, ... has a refused name."""
    pytest.importorskip("numpy")
    pytest.importorskip("sympy")
    pytest.importorskip("networkx")
    import sympy.abc, sympy.stats  # noqa: E401, F401

    dangerous = {
        "os", "sys", "builtins", "importlib", "subprocess", "socket", "shutil", "pathlib", "io", "pickle",
        "ctypes", "types", "inspect", "codecs", "tempfile", "posix", "nt", "gc", "marshal", "threading",
        "linecache", "code", "runpy", "urllib.request", "signal", "logging", "tokenize",
    }  # fmt: skip
    leaks = set()
    for name, module in list(sys.modules.items()):
        if name.partition(".")[0] not in sc.LIBRARIES or not isinstance(module, types.ModuleType):
            continue
        for attr, value in list(vars(module).items()):
            if isinstance(value, types.ModuleType) and value.__name__ in dangerous:
                if not check(f"x.{attr}"):
                    leaks.add(f"{name}.{attr} -> {value.__name__}")
            elif any(value is f for f in (eval, exec, compile, open, getattr, setattr, __import__)) and not check(f"x.{attr}"):
                leaks.add(f"{name}.{attr}")
    assert not leaks


def test_stdlib_members_hold_no_modules():
    import importlib

    for module in sc.STDLIB_MODULES - {"__future__"}:
        mod = importlib.import_module(module)
        members = sc._stdlib_members(module)
        assert members
        assert not [n for n in members if isinstance(getattr(mod, n, None), types.ModuleType)]
