"""Static screening of env.py. Never executes or imports package code.

Defence in depth: the container is the security boundary, this is the cheap
first filter that also catches accidental nondeterminism. The strategy is to
deny every *spelling* of a dangerous object:

* imports come from an allowlist, and an imported module may only be used as
  ``module.name``, so each name taken from a module can be checked statically;
* reflection that turns strings into attribute lookups is refused, which makes
  every attribute access in the file literal, hence checkable by name;
* dunder identifiers come from a short allowlist.

Known limit: sympy evaluates string arguments almost everywhere. The visible
cases are refused, but a string computed at run time is left to the container.
"""

from __future__ import annotations

import ast
import importlib
import re
import types
import warnings
from functools import lru_cache
from typing import Iterator

from gymforge.ep.spec import MAX_PACKAGE_BYTES, Package

FUNCTIONS = {"generate": 2, "verify": 2, "solve": 1}

STDLIB_MODULES = frozenset(
    """__future__ bisect collections collections.abc copy dataclasses datetime decimal enum
    fractions functools hashlib heapq itertools json math operator random re statistics string
    textwrap typing unicodedata""".split()
)
LIBRARIES = frozenset({"numpy", "sympy", "networkx"})
# Paths that denote a module when written as an attribute chain. Others, such as
# sympy.simplify, are ambiguous and treated as plain members.
KNOWN_MODULES = STDLIB_MODULES | {
    "numpy", "numpy.linalg", "numpy.random", "numpy.fft", "numpy.polynomial", "numpy.typing",
    "numpy.ma", "numpy.char", "numpy.strings",
    "networkx", "networkx.algorithms", "networkx.generators",
    "sympy", "sympy.abc",
}  # fmt: skip
# Also importable, together with everything below them.
_IMPORTABLE_TREES = (
    "numpy.polynomial", "networkx.algorithms", "networkx.generators",
    "sympy.utilities.iterables", "sympy.printing.latex",
    *(f"sympy.{name}" for name in (
        "calculus", "combinatorics", "concrete", "core", "discrete", "functions", "geometry",
        "integrals", "logic", "matrices", "ntheory", "polys", "series", "sets", "simplify",
        "solvers", "stats",
    )),
)  # fmt: skip

BANNED_NAMES = frozenset(
    """eval exec compile open input breakpoint getattr setattr delattr vars globals locals dir
    help exit quit copyright credits license""".split()
)

# Attribute names refused on any object: modules and functions that libraries
# re-export, interpreter internals that need no dunder, and file I/O methods.
BANNED_ATTRIBUTES = frozenset(
    """os posix nt posixpath ntpath sys builtins bltns importlib imp subprocess socket ctypes shutil
    pathlib io pickle marshal tempfile codecs types inspect threading multiprocessing gc runpy
    pkgutil linecache traceback webbrowser urllib http asyncio doctest pdb timeit pydoc zipfile
    tarfile glob gzip bz2 lzma fileinput logging sysconfig contextlib warnings weakref
    concurrent
    import_module exec_module load_module
    gi_frame gi_code gi_yieldfrom cr_frame cr_code cr_origin cr_await ag_frame ag_code ag_await
    f_back f_builtins f_code f_globals f_locals f_trace tb_frame tb_next co_code co_consts mro
    tofile dump get_field format_map ctypeslib""".split()
)
# ``import os as _os`` and ``_open = open`` are common inside libraries.
_PRIVATE_ALIASES = frozenset(f"_{n}" for n in BANNED_ATTRIBUTES | {"open", "eval", "exec"})

ALLOWED_DUNDER_NAMES = frozenset({"__name__", "__doc__", "__all__", "__slots__", "__version__", "__author__"})
ALLOWED_DUNDER_ATTRIBUTES = frozenset(
    "__init__ __name__ __post_init__ __repr__ __str__ __eq__ __lt__ __hash__ __len__ __doc__".split()
)
ALLOWED_DUNDER_METHODS = frozenset(
    f"__{n}__"
    for n in """init post_init repr str eq ne lt le gt ge hash bool len iter next reversed getitem setitem
    delitem contains missing call enter exit add radd iadd sub rsub isub mul rmul imul truediv
    rtruediv floordiv rfloordiv mod rmod divmod pow rpow matmul rmatmul neg pos abs invert and rand
    or ror xor rxor lshift rshift int float index round""".split()
)
# Dunders that matter when smuggled in a string (sympify, str.format, ...).
_STRING_DUNDER = re.compile(
    r"__(?:class|bases?|mro|subclasses|globals|builtins?|import|dict|code|closure|func|self|"
    r"getattr(?:ibute)?|setattr|reduce(?:_ex)?|loader|spec|module|wrapped|traceback|match_args|"
    r"instancecheck|annotations)__"
)
_FORMAT_TRAVERSAL = re.compile(r"\{[^{}]*[.\[]\s*_+\w")
_CODING_COOKIE = re.compile(r"^[ \t\f]*#.*?coding[:=][ \t]*([-\w.]+)")

# Members of allowed stdlib modules that evaluate strings, traverse attributes
# by string, build classes dynamically or touch files.
DENIED_STDLIB = frozenset(
    """string.Formatter operator.attrgetter operator.methodcaller functools.update_wrapper
    functools.singledispatch functools.singledispatchmethod dataclasses.make_dataclass
    json.load json.dump hashlib.file_digest""".split()
)
# Where __all__ is mostly unwanted, list what is wanted.
ALLOWED_MEMBERS = {
    "enum": frozenset("Enum IntEnum StrEnum Flag IntFlag auto unique".split()),
    "typing": frozenset(
        """Any Annotated Callable ClassVar Collection Counter DefaultDict Deque Dict Final FrozenSet
        Generator Generic Hashable Iterable Iterator List Literal Mapping MutableMapping
        MutableSequence MutableSet NamedTuple NewType NoReturn Optional OrderedDict Protocol Self
        Sequence Set Sized Tuple Type TypeAlias TypedDict TypeVar Union cast overload""".split()
    ),
}
# Refused anywhere in an attribute chain that starts at the library.
DENIED_LIBRARY = {
    "numpy": frozenset(
        """load save savez savez_compressed savetxt loadtxt genfromtxt fromfile fromregex memmap
        ctypeslib f2py testing lib core rec distutils show_config show_runtime get_include info
        open_memmap DataSource""".split()
    ),
    "sympy": frozenset(
        """sympify parse_expr lambdify lambdastr implemented_function autowrap ufuncify binary_function
        preview plot plot_implicit plot_parametric plot_backends textplot pager_print print_gtk
        init_session init_printing register_handler remove_handler test doctest source var
        parsing plotting interactive external testing codegen multipledispatch""".split()
    ),
    "networkx": frozenset(
        """drawing readwrite utils lazy_imports config nx_agraph nx_latex nx_pydot nx_pylab
        view_pygraphviz open_file argmap""".split()
    ),
}
_NETWORKX_IO = re.compile(r"^(?:read|write|draw)(?:_|$)")

# Constructors that are deterministic only when given a seed.
SEEDED = frozenset(
    ["random.Random"]
    + [f"numpy.random.{n}" for n in "default_rng RandomState SeedSequence PCG64 PCG64DXSM MT19937 Philox SFC64".split()]
)
_RANDOM_TYPES = SEEDED | {"numpy.random.Generator", "numpy.random.BitGenerator"}
_RANDOM_SYMPY = frozenset({"randMatrix", "random_poly", "randprime", "sample", "sample_iter", "random"})
_RANDOM_GRAPHS = frozenset(
    """erdos_renyi_graph watts_strogatz_graph newman_watts_strogatz_graph barabasi_albert_graph
    connected_watts_strogatz_graph dual_barabasi_albert_graph extended_barabasi_albert_graph
    powerlaw_cluster_graph configuration_model directed_configuration_model expected_degree_graph
    stochastic_block_model planted_partition_graph relaxed_caveman_graph LFR_benchmark_graph
    scale_free_graph gn_graph gnr_graph gnc_graph waxman_graph navigable_small_world_graph
    geographical_threshold_graph duplication_divergence_graph partial_duplication_graph""".split()
)

# Bases to inherit from; calling them builds a class from strings.
_NOT_CALLABLE = frozenset(
    {"typing.TypedDict"} | {f"enum.{n}" for n in ("Enum", "IntEnum", "StrEnum", "Flag", "IntFlag")}
)
_CLASS_DECORATORS = frozenset({"dataclasses.dataclass", "functools.total_ordering", "enum.unique"})
# sympy callables that parse a string without evaluating it.
_SYMPY_STRING_OK = frozenset(
    """Symbol symbols Dummy Wild Function WildFunction Integer Rational Float MatrixSymbol
    IndexedBase Idx numbered_symbols symarray matrix_symbols""".split()
)


def _is_dunder(name: str) -> bool:
    return name.startswith("__") and name.endswith("__") and len(name) > 4


def _importable(module: str) -> bool:
    return module in KNOWN_MODULES or any(module == t or module.startswith(t + ".") for t in _IMPORTABLE_TREES)


@lru_cache(maxsize=None)
def _stdlib_members(module: str) -> frozenset[str]:
    """Public, non-module members of an allowed stdlib module (which is safe to import)."""
    mod = importlib.import_module(module)
    names = ALLOWED_MEMBERS.get(module) or getattr(mod, "__all__", None) or dir(mod)
    return frozenset(
        n
        for n in names
        if not n.startswith("_")
        and f"{module}.{n}" not in DENIED_STDLIB
        and not isinstance(getattr(mod, n, None), types.ModuleType)
    )


class _Checker:
    def __init__(self, tree: ast.Module):
        self.tree = tree
        self.reasons: set[str] = set()
        self.parent: dict[ast.AST, ast.AST] = {}
        self.nodes: list[ast.AST] = []
        for node in ast.walk(tree):
            self.nodes.append(node)
            for child in ast.iter_child_nodes(node):
                self.parent[child] = node
        self.targets: dict[str, str] = {}  # local name -> dotted import target
        self.modules: set[str] = set()  # local names bound to modules
        self.bound = {
            n.id if isinstance(n, ast.Name) else n.arg
            for n in self.nodes
            if isinstance(n, ast.arg) or (isinstance(n, ast.Name) and not isinstance(n.ctx, ast.Load))
        }

    def flag(self, code: str, name: str) -> None:
        self.reasons.add(f"{code}:{name[:80]}")

    def run(self) -> set[str]:
        for node in self.nodes:
            if isinstance(node, ast.Import):
                self.check_import(node)
            elif isinstance(node, ast.ImportFrom):
                self.check_import_from(node)
        for name in self.modules & self.bound:
            self.flag("module_rebound", name)
        for node in self.nodes:
            self.check_identifiers(node)
            handler = getattr(self, f"check_{type(node).__name__}", None)
            if handler is not None:
                handler(node)
        for name, arity in FUNCTIONS.items():
            self.check_function(name, arity)
        return self.reasons

    # -- imports --

    def bind(self, local: str, target: str, is_module: bool) -> None:
        if self.targets.setdefault(local, target) != target:
            self.flag("import_rebound", local)
        if is_module:
            self.modules.add(local)

    def import_ok(self, module: str) -> bool:
        if _importable(module):
            return True
        root = module.partition(".")[0]
        self.flag("import_banned", module if root in STDLIB_MODULES | LIBRARIES else root)
        return False

    def check_import(self, node: ast.Import) -> None:
        for alias in node.names:
            if self.import_ok(alias.name):
                if alias.asname:
                    self.bind(alias.asname, alias.name, True)
                else:
                    root = alias.name.partition(".")[0]
                    self.bind(root, root, True)

    def check_import_from(self, node: ast.ImportFrom) -> None:
        if node.level:
            return self.flag("import_relative", "." * min(node.level, 3) + (node.module or ""))
        if not self.import_ok(node.module):
            return
        for alias in node.names:
            if alias.name == "*":
                self.flag("import_star", node.module)
                continue
            target = f"{node.module}.{alias.name}"
            is_module = target in KNOWN_MODULES
            if not is_module:
                self.check_member(node.module, alias.name)
            self.bind(alias.asname or alias.name, target, is_module)

    # -- names taken from modules --

    def resolve(self, node: ast.AST) -> str | None:
        """Dotted import path of a Name/Attribute chain, or None if it is not one."""
        parts = []
        while isinstance(node, ast.Attribute):
            parts.append(node.attr)
            node = node.value
        if not isinstance(node, ast.Name) or node.id not in self.targets:
            return None
        return ".".join([self.targets[node.id], *reversed(parts)])

    def check_member(self, module: str, name: str) -> None:
        """``module`` is an allowed module, or a dotted path inside a library."""
        path = f"{module}.{name}"
        root = module.partition(".")[0]
        if module in STDLIB_MODULES:
            if module == "random" and name != "Random" and not name.startswith("_"):
                self.flag("nondeterministic", path)
            elif module != "__future__" and name not in _stdlib_members(module):
                self.flag("attribute_banned", path)
        elif root in LIBRARIES:
            if (
                name.startswith("_")
                or name in DENIED_LIBRARY[root]
                or name in BANNED_ATTRIBUTES
                or (root == "networkx" and _NETWORKX_IO.match(name))
            ):
                self.flag("attribute_banned", path)
            elif module == "numpy.random" and path not in _RANDOM_TYPES:
                self.flag("nondeterministic", path)
            elif root == "sympy" and name in _RANDOM_SYMPY:
                self.flag("nondeterministic", path)

    def check_reference(self, node: ast.expr) -> None:
        """Rules for a use of something imported, looked at together with its context."""
        path = self.resolve(node)
        if path is None:
            return
        parent = self.parent.get(node)
        called = isinstance(parent, ast.Call) and parent.func is node
        if path in KNOWN_MODULES or (isinstance(node, ast.Name) and node.id in self.modules):
            if not (isinstance(parent, ast.Attribute) and parent.value is node):
                self.flag("module_escape", path)
        elif path in _NOT_CALLABLE and called:
            self.flag("call_banned", path)
        elif path == "functools.wraps":
            # Extra arguments name attributes to copy: getattr by another name.
            if not (called and len(parent.args) == 1 and not parent.keywords) or isinstance(parent.args[0], ast.Starred):
                self.flag("call_banned", path)
        elif path == "dataclasses.dataclass":
            # It execs source built from field names, which only the class syntax makes identifiers.
            site = parent if called else node
            owner = self.parent.get(site)
            if not (isinstance(owner, ast.ClassDef) and site in owner.decorator_list) or (called and parent.args):
                self.flag("call_banned", path)

    # -- identifiers and strings --

    def check_identifiers(self, node: ast.AST) -> None:
        if isinstance(node, (ast.Constant, ast.Import, ast.ImportFrom, ast.alias)):
            if isinstance(node, ast.alias) and node.asname:
                self.check_name(node.asname)
            return
        if isinstance(node, ast.Attribute):
            return self.check_attr_name(node.attr)
        if isinstance(node, ast.MatchClass):
            # ``case object(__globals__=g)`` is an attribute read.
            for attr in node.kwd_attrs:
                self.check_attr_name(attr)
            return
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if _is_dunder(node.name) and isinstance(self.parent.get(node), ast.ClassDef):
                if node.name not in ALLOWED_DUNDER_METHODS:
                    self.flag("dunder_banned", node.name)
            else:
                self.check_name(node.name)
            return
        for _, value in ast.iter_fields(node):
            for item in value if isinstance(value, list) else (value,):
                if isinstance(item, str):
                    self.check_name(item)

    def check_name(self, name: str) -> None:
        if name in BANNED_NAMES or name == "__import__":
            self.flag("name_banned", name)
        elif _is_dunder(name) and name not in ALLOWED_DUNDER_NAMES:
            self.flag("dunder_banned", name)

    def check_attr_name(self, name: str) -> None:
        if _is_dunder(name):
            if name not in ALLOWED_DUNDER_ATTRIBUTES:
                self.flag("dunder_banned", name)
        elif name in BANNED_ATTRIBUTES or name in _PRIVATE_ALIASES:
            self.flag("attribute_banned", name)

    def check_Constant(self, node: ast.Constant) -> None:
        text = node.value
        if isinstance(text, bytes):
            text = text.decode("latin-1")
        if isinstance(text, str):
            for match in _STRING_DUNDER.finditer(text):
                self.flag("string_dunder", match.group())
            if _FORMAT_TRAVERSAL.search(text):
                self.reasons.add("format_traversal")

    # -- expressions --

    def check_Name(self, node: ast.Name) -> None:
        self.check_reference(node)
        if not isinstance(node.ctx, ast.Load) or node.id in self.targets:
            return
        if node.id == "type":
            self.check_type(node)
        elif node.id == "id" and "id" not in self.bound:
            self.flag("nondeterministic", "id")
        elif node.id == "hash" and "hash" not in self.bound:
            # str hashes differ between processes unless PYTHONHASHSEED is fixed.
            scope = self.parent.get(node)
            while scope is not None and not isinstance(scope, ast.FunctionDef):
                scope = self.parent.get(scope)
            if scope is None or scope.name != "__hash__":
                self.flag("nondeterministic", "hash")

    def check_type(self, node: ast.Name) -> None:
        """Only ``type(x)`` as an operand: the metaclass itself can forge any dunder."""
        call = self.parent.get(node)
        ok = (
            isinstance(call, ast.Call)
            and call.func is node
            and len(call.args) == 1
            and not call.keywords
            and not isinstance(call.args[0], ast.Starred)
            and isinstance(self.parent.get(call), (ast.Compare, ast.Attribute, ast.FormattedValue))
        )
        if not ok and not self.in_annotation(node):
            self.flag("name_banned", "type")

    def in_annotation(self, node: ast.AST) -> bool:
        while (parent := self.parent.get(node)) is not None:
            if isinstance(parent, (ast.arg, ast.AnnAssign)) and parent.annotation is node:
                return True
            if isinstance(parent, ast.FunctionDef) and parent.returns is node:
                return True
            if not isinstance(parent, (ast.Subscript, ast.Tuple, ast.BinOp)):
                return False
            node = parent
        return False

    def check_Attribute(self, node: ast.Attribute) -> None:
        base = self.resolve(node.value)
        if base is not None and f"{base}.{node.attr}" not in KNOWN_MODULES:
            self.check_member(base, node.attr)
        self.check_reference(node)
        if node.attr in ("now", "utcnow", "today") and any(
            t.partition(".")[0] == "datetime" for t in self.targets.values()
        ):
            self.flag("nondeterministic", f"datetime.{node.attr}")

    def check_Call(self, node: ast.Call) -> None:
        if isinstance(node.func, ast.Attribute) and node.func.attr == "seed" and not node.args and not node.keywords:
            self.flag("nondeterministic", "seed")
        path = self.resolve(node.func)
        if path is None:
            return
        root, _, name = path.partition(".")
        name = name.rpartition(".")[2] or name
        if path in SEEDED:
            given = [*node.args, *(k.value for k in node.keywords)]
            if not given or (isinstance(given[0], ast.Constant) and given[0].value is None):
                self.flag("nondeterministic", path)
        elif root == "networkx" and ("random" in name or name in _RANDOM_GRAPHS) and "non_random" not in name:
            seed = next((k.value for k in node.keywords if k.arg == "seed"), None)
            if seed is None or (isinstance(seed, ast.Constant) and seed.value is None):
                self.flag("nondeterministic", path)
        elif root == "sympy" and name not in _SYMPY_STRING_OK:
            if any(self.is_untrusted_string(a) for a in node.args):
                self.flag("sympy_eval", path)

    def is_untrusted_string(self, node: ast.expr) -> bool:
        """A string expression, or the model's response, handed to an evaluating sympy call."""
        if isinstance(node, ast.JoinedStr):
            return True
        if isinstance(node, ast.BinOp):
            return any(
                isinstance(side, ast.JoinedStr) or (isinstance(side, ast.Constant) and isinstance(side.value, str))
                for side in (node.left, node.right)
            )
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            return node.func.attr in ("format", "join", "strip", "replace", "lower", "upper")
        if isinstance(node, ast.Name):
            return node.id in self.response_names()
        return isinstance(node, ast.Constant) and isinstance(node.value, str) and "(" in node.value

    def response_names(self) -> set[str]:
        for stmt in self.tree.body:
            if isinstance(stmt, ast.FunctionDef) and stmt.name == "verify":
                positional = stmt.args.posonlyargs + stmt.args.args
                return {a.arg for a in positional[1:2]}
        return set()

    # -- classes and functions --

    def check_ClassDef(self, node: ast.ClassDef) -> None:
        for kw in node.keywords:
            if kw.arg is None or kw.arg == "metaclass":
                self.flag("metaclass_banned", node.name)
        for deco in node.decorator_list:
            path = self.resolve(deco.func if isinstance(deco, ast.Call) else deco)
            if path not in _CLASS_DECORATORS:
                self.flag("class_decorator_banned", path or node.name)

    def top_level_bindings(self) -> Iterator[tuple[str, ast.AST]]:
        """Everything that can bind a module global, except inside function bodies."""
        stack: list[ast.AST] = list(self.tree.body)
        while stack:
            node = stack.pop()
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                yield node.name, node
                continue
            if isinstance(node, ast.Lambda):
                continue
            if isinstance(node, ast.alias):
                yield (node.asname or node.name).partition(".")[0], node
            elif isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load):
                yield node.id, node
            stack.extend(ast.iter_child_nodes(node))

    def check_function(self, name: str, arity: int) -> None:
        bindings = [n for bound, n in self.top_level_bindings() if bound == name]
        defs = [n for n in self.tree.body if isinstance(n, ast.FunctionDef) and n.name == name]
        if not defs:
            return self.flag("missing_function", name)
        if len(bindings) > 1 or any(isinstance(n, ast.Global) and name in n.names for n in self.nodes):
            self.flag("redefined_function", name)
        fn = defs[-1]
        if fn.decorator_list:
            self.flag("decorated_function", name)
        a = fn.args
        positional = len(a.posonlyargs) + len(a.args)
        required = positional - len(a.defaults)
        if (
            required > arity
            or (positional < arity and a.vararg is None)
            or any(default is None for default in a.kw_defaults)
        ):
            self.flag("bad_signature", name)


def static_check(package: Package) -> list[str]:
    """Return sorted, stable reason codes; an empty list means the package passes."""
    if sum(map(len, package.files.values())) > MAX_PACKAGE_BYTES:
        return ["package_too_large"]
    try:
        source = package.source
    except (KeyError, UnicodeDecodeError):
        return ["not_utf8"]
    reasons = set()
    for line in source.splitlines()[:2]:
        cookie = _CODING_COOKIE.match(line)
        if cookie and cookie[1].lower().replace("_", "-") not in ("utf-8", "utf8"):
            reasons.add("encoding_cookie")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            tree = ast.parse(source, "env.py")
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return sorted(reasons | {"syntax_error"})
    return sorted(reasons | _Checker(tree).run())
