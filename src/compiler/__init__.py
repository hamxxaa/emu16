"""
Toy Compiler Package

This package contains the main components of a simple toy compiler:
- Tokenizer: Breaks source code into tokens (in lexer module)
- Parser: Converts tokens into AST (in parser module)
- TACGenerator: Generates Three Address Code from AST (in codegen module)
- Optimizer: Optimizes TAC (in optimization module)
- EmuBackend: Generates the EMU16 ROM from TAC (in backend module)
"""

__version__ = "1.0.0"
__author__ = "Toy Compiler Team"

from .compiler import compile_program
from lexer import Tokenizer
from parser import Parser
from codegen import TACGenerator
from optimization import Optimizer
from backend import EmuBackend

__all__ = [
    'compile_program',
    'Tokenizer',
    'Parser', 
    'TACGenerator',
    'Optimizer',
    'EmuBackend'
]