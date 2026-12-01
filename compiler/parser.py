"""Recursive-descent parser for MutyX.

Grammar summary (full EBNF in docs/language.md)::

    program      := statement*
    statement    := entityDecl | displayStmt | whenStmt | loopStmt
                  | taskDecl | returnStmt | includeStmt | structureDecl
                  | breakStmt | continueStmt | assignment | exprStmt
    entityDecl   := "entity" IDENT (":" IDENT)? "=" expression "; "?
    displayStmt  := "display" expression "; "?
    whenStmt     := "when" expression block ("elsewhen" expression? block)*
                    ("else" block)?
    loopStmt     := "loop" (expression | block) block
    taskDecl     := "task" IDENT "(" params? ")" ("->" IDENT)? block
    returnStmt   := "return" expression?
    includeStmt  := "include" (IDENT | TEXT)
    structureDecl:= "structure" IDENT "{" (IDENT ":" IDENT ","?)* "}"
    assignment   := IDENT ("="|"+="|"-="|"*="|"/="|"%=") expression
    expression   := orExpr
"""

from __future__ import annotations

from .ast_nodes import (
    Assignment,
    Binary,
    Block,
    BooleanLiteral,
    BreakStmt,
    Call,
    ContinueStmt,
    DisplayStmt,
    EachLoopStmt,
    EntityDecl,
    ExpressionStmt,
    FieldAssignment,
    FieldDecl,
    Identifier,
    IncludeStmt,
    IndexAccess,
    IndexAssignment,
    ListLiteral,
    LoopStmt,
    MemberAccess,
    NumberLiteral,
    Parameter,
    Program,
    ReturnStmt,
    StructureDecl,
    TaskDecl,
    TextLiteral,
    Unary,
    UnsafeStmt,
    WhenBranch,
    WhenStmt,
)
from .diagnostics import (
    MTX_INVALID_ASSIGNMENT_TARGET,
    MTX_UNEXPECTED_EOF,
    MTX_UNEXPECTED_TOKEN,
    DiagnosticBag,
)
from .tokens import COMPOUND_ASSIGN, Token, TokenType, describe


MAX_SYNTAX_ERRORS = 25

#: Tokens that can begin a statement; used to resynchronise after an error.
STATEMENT_STARTS = frozenset(
    {
        TokenType.KW_ENTITY,
        TokenType.KW_DISPLAY,
        TokenType.KW_WHEN,
        TokenType.KW_LOOP,
        TokenType.KW_TASK,
        TokenType.KW_RETURN,
        TokenType.KW_INCLUDE,
        TokenType.KW_STRUCTURE,
        TokenType.KW_UNSAFE,
        TokenType.KW_BREAK,
        TokenType.KW_CONTINUE,
    }
)


class ParseError(Exception):
    """Internal control-flow exception: aborts the current statement."""


class Parser:
    def __init__(
        self,
        tokens: list[Token],
        file: str = "<source>",
        diagnostics: DiagnosticBag | None = None,
    ) -> None:
        self.tokens = tokens
        self.file = file
        self.diagnostics = (
            diagnostics if diagnostics is not None else DiagnosticBag(file=file)
        )
        self.current = 0
        self._syntax_error_count = 0
        self._last_error_line = 1

    # -- public API ----------------------------------------------------
    def parse(self) -> Program:
        """Parse the whole file, recovering after each bad statement.

        Recovery keeps going so one file can report several independent syntax
        errors instead of stopping at the first (MutyX 0.2 behaviour).
        """
        statements = []
        while not self._check(TokenType.EOF):
            start = self.current
            try:
                stmt = self._statement()
                if stmt is not None:
                    statements.append(stmt)
            except ParseError:
                self._synchronize()
                if self.current == start:  # guarantee forward progress
                    self._advance()
            if self._syntax_error_count >= MAX_SYNTAX_ERRORS:
                break
        return Program(statements=statements, line=1, column=1)

    def _synchronize(self) -> None:
        """Skip tokens until a likely statement boundary."""
        moved = False
        while not self._check(TokenType.EOF):
            token = self._peek
            if token.type is TokenType.RBRACE:
                return  # let the enclosing block consume it
            if token.type is TokenType.SEMICOLON:
                self._advance()
                return
            if (
                moved
                and token.type in STATEMENT_STARTS
                and token.line > self._last_error_line
            ):
                return
            self._advance()
            moved = True

    # -- token plumbing ------------------------------------------------
    @property
    def _peek(self) -> Token:
        return self.tokens[self.current]

    def _peek_at(self, distance: int) -> Token:
        pos = min(self.current + distance, len(self.tokens) - 1)
        return self.tokens[pos]

    def _check(self, *types: TokenType) -> bool:
        return self._peek.type in types

    def _advance(self) -> Token:
        token = self._peek
        if token.type is not TokenType.EOF:
            self.current += 1
        return token

    def _match(self, *types: TokenType) -> Token | None:
        if self._check(*types):
            return self._advance()
        return None

    def _error(self, token: Token, code: str, message: str, suggestion=None) -> None:
        self.diagnostics.error(
            code,
            message,
            line=token.line,
            column=token.column,
            suggestion=suggestion,
        )
        self._syntax_error_count += 1
        self._last_error_line = token.line
        raise ParseError()

    def _expect(self, token_type: TokenType, message: str, suggestion=None) -> Token:
        if self._check(token_type):
            return self._advance()
        token = self._peek
        if token.type is TokenType.EOF:
            self.diagnostics.error(
                MTX_UNEXPECTED_EOF,
                message,
                line=token.line,
                column=token.column,
                suggestion=suggestion,
            )
            self._syntax_error_count += 1
            self._last_error_line = token.line
            raise ParseError()
        self._error(token, MTX_UNEXPECTED_TOKEN, message, suggestion)

    def _optional_semicolon(self) -> None:
        self._match(TokenType.SEMICOLON)

    def _type_name(self, message: str) -> str:
        """Parse a type reference: ``Name`` or ``Name[]``."""
        token = self._expect(TokenType.IDENTIFIER, message)
        name = token.lexeme
        if self._match(TokenType.LBRACKET):
            self._expect(
                TokenType.RBRACKET,
                "Expected ']' in the list type.",
                suggestion=f"Write '{name}[]' for a list of {name}.",
            )
            name += "[]"
        return name

    # -- statements ----------------------------------------------------
    def _statement(self):
        if self._match(TokenType.SEMICOLON):
            return None
        if self._check(TokenType.KW_ENTITY):
            return self._entity_decl()
        if self._check(TokenType.KW_DISPLAY):
            return self._display_stmt()
        if self._check(TokenType.KW_WHEN):
            return self._when_stmt()
        if self._check(TokenType.KW_LOOP):
            return self._loop_stmt()
        if self._check(TokenType.KW_UNSAFE):
            return self._unsafe_stmt()
        if self._check(TokenType.KW_TASK):
            return self._task_decl()
        if self._check(TokenType.KW_RETURN):
            return self._return_stmt()
        if self._check(TokenType.KW_INCLUDE):
            return self._include_stmt()
        if self._check(TokenType.KW_STRUCTURE):
            return self._structure_decl()
        if self._check(TokenType.KW_BREAK):
            token = self._advance()
            self._optional_semicolon()
            return BreakStmt(line=token.line, column=token.column)
        if self._check(TokenType.KW_CONTINUE):
            token = self._advance()
            self._optional_semicolon()
            return ContinueStmt(line=token.line, column=token.column)
        if self._check(TokenType.KW_ELSE, TokenType.KW_ELSEWHEN):
            token = self._peek
            self._error(
                token,
                MTX_UNEXPECTED_TOKEN,
                "'else' / 'elsewhen' without a matching 'when'.",
                suggestion="Attach the branch to a preceding 'when' block.",
            )

        if self._check(TokenType.IDENTIFIER) and self._is_assignment_start():
            return self._assignment()

        expr = self._expression()
        self._optional_semicolon()
        return ExpressionStmt(
            expression=expr, line=expr.line, column=expr.column
        )

    def _entity_decl(self):
        token = self._advance()  # entity
        name = self._expect(
            TokenType.IDENTIFIER,
            "Expected a name after 'entity'.",
            suggestion="Write 'entity name = value'.",
        )
        type_name = None
        if self._match(TokenType.COLON):
            type_name = self._type_name(
                "Expected a type name after ':' (Number, Decimal, Text, Boolean, a structure, or Name[])."
            )
        self._expect(
            TokenType.EQUAL,
            "Expected '=' and an initial value in an entity declaration.",
            suggestion="MutyX 0.1 requires every entity to be initialised: 'entity x = 0'.",
        )
        value = self._expression()
        self._optional_semicolon()
        return EntityDecl(
            name=name.lexeme,
            type_name=type_name,
            value=value,
            line=token.line,
            column=token.column,
        )

    def _display_stmt(self):
        token = self._advance()  # display
        value = self._expression()
        self._optional_semicolon()
        return DisplayStmt(value=value, line=token.line, column=token.column)

    def _when_stmt(self):
        token = self._advance()  # when
        condition = self._expression()
        body = self._block()
        branches = [
            WhenBranch(
                condition=condition, body=body, line=token.line, column=token.column
            )
        ]
        seen_catch_all = False
        while self._check(TokenType.KW_ELSEWHEN):
            branch_token = self._advance()
            if seen_catch_all:
                self._error(
                    branch_token,
                    MTX_UNEXPECTED_TOKEN,
                    "A catch-all branch must be the final branch of a 'when' statement.",
                )
            cond = None
            if not self._check(TokenType.LBRACE):
                cond = self._expression()
            branch_body = self._block()
            if cond is None:
                seen_catch_all = True
            branches.append(
                WhenBranch(
                    condition=cond,
                    body=branch_body,
                    line=branch_token.line,
                    column=branch_token.column,
                )
            )
        if self._match(TokenType.KW_ELSE):
            else_token = self.tokens[self.current - 1]
            if seen_catch_all:
                self._error(
                    else_token,
                    MTX_UNEXPECTED_TOKEN,
                    "'else' can only appear once, as the final branch.",
                )
            else_body = self._block()
            branches.append(
                WhenBranch(
                    condition=None,
                    body=else_body,
                    line=else_token.line,
                    column=else_token.column,
                )
            )
            if self._check(TokenType.KW_ELSEWHEN, TokenType.KW_ELSE):
                self._error(
                    self._peek,
                    MTX_UNEXPECTED_TOKEN,
                    "A catch-all branch must be the final branch of a 'when' statement.",
                )
        return WhenStmt(branches=branches, line=token.line, column=token.column)

    def _unsafe_stmt(self):
        token = self._advance()  # unsafe
        body = self._block()
        return UnsafeStmt(body=body, line=token.line, column=token.column)

    def _loop_stmt(self):
        token = self._advance()  # loop
        if self._match(TokenType.KW_EACH):
            iterable = self._expression()
            self._expect(
                TokenType.KW_AS,
                "Expected 'as' after the collection in 'loop each'.",
                suggestion="Write 'loop each values as item { ... }'.",
            )
            target = self._expect(
                TokenType.IDENTIFIER,
                "Expected a name after 'as'.",
                suggestion="Write 'loop each values as item { ... }'.",
            )
            body = self._block()
            return EachLoopStmt(
                iterable=iterable,
                target_name=target.lexeme,
                body=body,
                line=token.line,
                column=token.column,
            )
        count = None
        if not self._check(TokenType.LBRACE):
            count = self._expression()
        body = self._block()
        return LoopStmt(
            count=count, body=body, line=token.line, column=token.column
        )

    def _task_decl(self):
        token = self._advance()  # task
        name = self._expect(
            TokenType.IDENTIFIER,
            "Expected a task name after 'task'.",
            suggestion="Write 'task name(param: Type) -> Type { ... }'.",
        )
        self._expect(
            TokenType.LPAREN,
            "Expected '(' after the task name.",
        )
        params: list[Parameter] = []
        if not self._check(TokenType.RPAREN):
            while True:
                param_name = self._expect(
                    TokenType.IDENTIFIER,
                    "Expected a parameter name.",
                    suggestion="Write 'name: Type' for each parameter.",
                )
                self._expect(
                    TokenType.COLON,
                    "Expected ':' after the parameter name.",
                    suggestion="MutyX parameters always declare a type: 'a: Number'.",
                )
                param_type = self._type_name(
                    "Expected a type name after ':'."
                )
                params.append(
                    Parameter(
                        name=param_name.lexeme,
                        type_name=param_type,
                        line=param_name.line,
                        column=param_name.column,
                    )
                )
                if not self._match(TokenType.COMMA):
                    break
        self._expect(
            TokenType.RPAREN,
            "Expected ')' after the parameter list.",
        )
        return_type = None
        if self._match(TokenType.ARROW):
            return_type = self._type_name(
                "Expected a return type after '->'."
            )
        body = self._block()
        return TaskDecl(
            name=name.lexeme,
            params=params,
            return_type_name=return_type,
            body=body,
            line=token.line,
            column=token.column,
        )

    def _return_stmt(self):
        token = self._advance()  # return
        value = None
        if not self._check(TokenType.RBRACE, TokenType.SEMICOLON, TokenType.EOF):
            value = self._expression()
        self._optional_semicolon()
        return ReturnStmt(value=value, line=token.line, column=token.column)

    def _include_stmt(self):
        token = self._advance()  # include
        module_token = self._match(TokenType.IDENTIFIER, TokenType.TEXT)
        if module_token is None:
            self._error(
                self._peek,
                MTX_UNEXPECTED_TOKEN,
                "Expected a module name after 'include'.",
                suggestion="For example: 'include math'.",
            )
        module = (
            module_token.value
            if module_token.type is TokenType.TEXT
            else module_token.lexeme
        )
        self._optional_semicolon()
        return IncludeStmt(module=str(module), line=token.line, column=token.column)

    def _structure_decl(self):
        token = self._advance()  # structure
        name = self._expect(
            TokenType.IDENTIFIER, "Expected a structure name after 'structure'."
        )
        self._expect(TokenType.LBRACE, "Expected '{' to open the structure body.")
        fields: list[FieldDecl] = []
        while not self._check(TokenType.RBRACE):
            if self._check(TokenType.EOF):
                self._error(
                    self._peek,
                    MTX_UNEXPECTED_EOF,
                    "Unterminated structure declaration.",
                    suggestion="Close the structure with '}'.",
                )
            field_name = self._expect(
                TokenType.IDENTIFIER, "Expected a field name."
            )
            self._expect(
                TokenType.COLON,
                "Expected ':' after the field name.",
                suggestion="Write 'name: Type' for each field.",
            )
            field_type = self._type_name(
                "Expected a field type after ':'."
            )
            fields.append(
                FieldDecl(
                    name=field_name.lexeme,
                    type_name=field_type,
                    line=field_name.line,
                    column=field_name.column,
                )
            )
            self._match(TokenType.COMMA)
            self._match(TokenType.SEMICOLON)
        self._expect(TokenType.RBRACE, "Expected '}' to close the structure body.")
        return StructureDecl(
            name=name.lexeme,
            fields=fields,
            line=token.line,
            column=token.column,
        )

    def _is_assignment_start(self) -> bool:
        """True when the statement is an assignment (``x =``, ``x.f =``, ``x[i].f =``)."""
        if not self._check(TokenType.IDENTIFIER):
            return False

        def token_at(index: int) -> Token:
            return self.tokens[min(index, len(self.tokens) - 1)]

        assignment_tokens = {TokenType.EQUAL} | COMPOUND_ASSIGN
        position = self.current + 1
        while True:
            token = token_at(position)
            if token.type is TokenType.DOT:
                if token_at(position + 1).type is not TokenType.IDENTIFIER:
                    return False
                position += 2
            elif token.type is TokenType.LBRACKET:
                depth = 0
                while True:
                    current = token_at(position)
                    if current.type is TokenType.EOF:
                        return False
                    if current.type is TokenType.LBRACKET:
                        depth += 1
                    elif current.type is TokenType.RBRACKET:
                        depth -= 1
                        if depth == 0:
                            position += 1
                            break
                    position += 1
            else:
                break
        return token_at(position).type in assignment_tokens

    def _assignment_op(self) -> str:
        token = self._peek
        mapping = {
            TokenType.EQUAL: "=",
            TokenType.PLUS_EQUAL: "+",
            TokenType.MINUS_EQUAL: "-",
            TokenType.STAR_EQUAL: "*",
            TokenType.SLASH_EQUAL: "/",
            TokenType.PERCENT_EQUAL: "%",
        }
        if token.type not in mapping:
            self._error(
                token,
                MTX_UNEXPECTED_TOKEN,
                "Expected an assignment operator ('=', '+=', '-=', '*=', '/=', '%=').",
            )
        self._advance()
        return mapping[token.type]

    def _assignment(self):
        start_token = self._peek
        target = self._postfix()
        op = self._assignment_op()
        value = self._expression()
        self._optional_semicolon()

        if isinstance(target, Identifier):
            return Assignment(
                name=target.name,
                op=op,
                value=value,
                line=start_token.line,
                column=start_token.column,
            )
        if isinstance(target, IndexAccess) and isinstance(
            target.target, Identifier
        ):
            return IndexAssignment(
                name=target.target.name,
                index=target.index,
                op=op,
                value=value,
                line=start_token.line,
                column=start_token.column,
            )
        if isinstance(target, MemberAccess):
            return FieldAssignment(
                target=target.target,
                field=target.field,
                op=op,
                value=value,
                line=start_token.line,
                column=start_token.column,
            )
        self._error(
            start_token,
            MTX_INVALID_ASSIGNMENT_TARGET,
            "This expression cannot be assigned to.",
            suggestion=(
                "Assign to a name, a list element such as 'items[0]', or a "
                "structure field such as 'point.x'."
            ),
        )
        return None

    def _block(self) -> Block:
        token = self._expect(
            TokenType.LBRACE,
            "Expected '{' to start a block.",
            suggestion="Blocks are always braced: '{ ... }'.",
        )
        statements = []
        while not self._check(TokenType.RBRACE):
            if self._check(TokenType.EOF):
                self._error(
                    self._peek,
                    MTX_UNEXPECTED_EOF,
                    "Unterminated block: reached end of file inside '{ }'.",
                    suggestion="Close the block with '}'.",
                )
            start = self.current
            try:
                stmt = self._statement()
                if stmt is not None:
                    statements.append(stmt)
            except ParseError:
                self._synchronize()
                if self.current == start:
                    self._advance()
            if self._syntax_error_count >= MAX_SYNTAX_ERRORS:
                break
        self._expect(TokenType.RBRACE, "Expected '}' to close the block.")
        return Block(statements=statements, line=token.line, column=token.column)

    # -- expressions ---------------------------------------------------
    def _expression(self):
        return self._or()

    def _or(self):
        expr = self._and()
        while self._match(TokenType.KW_OR):
            op_token = self.tokens[self.current - 1]
            right = self._and()
            expr = Binary(
                op="or",
                left=expr,
                right=right,
                line=op_token.line,
                column=op_token.column,
            )
        return expr

    def _and(self):
        expr = self._bitwise_or()
        while self._match(TokenType.KW_AND):
            op_token = self.tokens[self.current - 1]
            right = self._bitwise_or()
            expr = Binary(
                op="and",
                left=expr,
                right=right,
                line=op_token.line,
                column=op_token.column,
            )
        return expr

    def _bitwise_or(self):
        return self._bitwise_chain(self._bitwise_xor, TokenType.PIPE, "|")

    def _bitwise_xor(self):
        return self._bitwise_chain(self._bitwise_and, TokenType.CARET, "^")

    def _bitwise_and(self):
        return self._bitwise_chain(self._equality, TokenType.AMP, "&")

    def _bitwise_chain(self, operand, token_type, op):
        expr = operand()
        while self._check(token_type):
            op_token = self._advance()
            right = operand()
            expr = Binary(
                op=op,
                left=expr,
                right=right,
                line=op_token.line,
                column=op_token.column,
            )
        return expr

    def _equality(self):
        expr = self._comparison()
        while self._check(TokenType.EQUAL_EQUAL, TokenType.BANG_EQUAL):
            op_token = self._advance()
            op = "==" if op_token.type is TokenType.EQUAL_EQUAL else "!="
            right = self._comparison()
            expr = Binary(
                op=op, left=expr, right=right, line=op_token.line, column=op_token.column
            )
        return expr

    def _comparison(self):
        expr = self._shift()
        while self._check(
            TokenType.LESS,
            TokenType.LESS_EQUAL,
            TokenType.GREATER,
            TokenType.GREATER_EQUAL,
        ):
            op_token = self._advance()
            op = {
                TokenType.LESS: "<",
                TokenType.LESS_EQUAL: "<=",
                TokenType.GREATER: ">",
                TokenType.GREATER_EQUAL: ">=",
            }[op_token.type]
            right = self._shift()
            expr = Binary(
                op=op, left=expr, right=right, line=op_token.line, column=op_token.column
            )
        return expr

    def _shift(self):
        expr = self._additive()
        while self._check(TokenType.SHIFT_LEFT, TokenType.SHIFT_RIGHT):
            op_token = self._advance()
            op = "<<" if op_token.type is TokenType.SHIFT_LEFT else ">>"
            right = self._additive()
            expr = Binary(
                op=op,
                left=expr,
                right=right,
                line=op_token.line,
                column=op_token.column,
            )
        return expr

    def _additive(self):
        expr = self._multiplicative()
        while self._check(TokenType.PLUS, TokenType.MINUS):
            op_token = self._advance()
            op = "+" if op_token.type is TokenType.PLUS else "-"
            right = self._multiplicative()
            expr = Binary(
                op=op, left=expr, right=right, line=op_token.line, column=op_token.column
            )
        return expr

    def _multiplicative(self):
        expr = self._unary()
        while self._check(TokenType.STAR, TokenType.SLASH, TokenType.PERCENT):
            op_token = self._advance()
            op = {
                TokenType.STAR: "*",
                TokenType.SLASH: "/",
                TokenType.PERCENT: "%",
            }[op_token.type]
            right = self._unary()
            expr = Binary(
                op=op, left=expr, right=right, line=op_token.line, column=op_token.column
            )
        return expr

    def _unary(self):
        if self._check(TokenType.MINUS):
            op_token = self._advance()
            operand = self._unary()
            return Unary(
                op="-",
                operand=operand,
                line=op_token.line,
                column=op_token.column,
            )
        if self._check(TokenType.KW_NOT):
            op_token = self._advance()
            operand = self._unary()
            return Unary(
                op="not",
                operand=operand,
                line=op_token.line,
                column=op_token.column,
            )
        if self._check(TokenType.TILDE):
            op_token = self._advance()
            operand = self._unary()
            return Unary(
                op="~",
                operand=operand,
                line=op_token.line,
                column=op_token.column,
            )
        return self._postfix()

    def _postfix(self):
        expression = self._primary()
        while True:
            if self._match(TokenType.LBRACKET):
                bracket = self.tokens[self.current - 1]
                index = self._expression()
                self._expect(
                    TokenType.RBRACKET, "Expected ']' after the index expression."
                )
                expression = IndexAccess(
                    target=expression,
                    index=index,
                    line=bracket.line,
                    column=bracket.column,
                )
                continue
            if self._match(TokenType.DOT):
                dot = self.tokens[self.current - 1]
                field_token = self._expect(
                    TokenType.IDENTIFIER, "Expected a field name after '.'."
                )
                expression = MemberAccess(
                    target=expression,
                    field=field_token.lexeme,
                    line=dot.line,
                    column=dot.column,
                )
                continue
            return expression

    def _primary(self):
        token = self._peek
        if self._match(TokenType.NUMBER):
            return NumberLiteral(
                value=token.value,
                is_decimal=False,
                raw=token.lexeme,
                line=token.line,
                column=token.column,
            )
        if self._match(TokenType.DECIMAL):
            return NumberLiteral(
                value=token.value,
                is_decimal=True,
                raw=token.lexeme,
                line=token.line,
                column=token.column,
            )
        if self._match(TokenType.TEXT):
            return TextLiteral(
                value=str(token.value), line=token.line, column=token.column
            )
        if self._check(TokenType.KW_TRUE, TokenType.KW_FALSE):
            self._advance()
            return BooleanLiteral(
                value=token.type is TokenType.KW_TRUE,
                line=token.line,
                column=token.column,
            )
        if self._match(TokenType.IDENTIFIER):
            name = token.lexeme
            if self._match(TokenType.DOT):
                field_token = self._expect(
                    TokenType.IDENTIFIER, "Expected a name after '.'."
                )
                if self._match(TokenType.LPAREN):
                    args = self._arguments()
                    return Call(
                        namespace=name,
                        name=field_token.lexeme,
                        args=args,
                        line=token.line,
                        column=token.column,
                    )
                return MemberAccess(
                    target=Identifier(
                        name=name, line=token.line, column=token.column
                    ),
                    field=field_token.lexeme,
                    line=token.line,
                    column=token.column,
                )
            if self._match(TokenType.LPAREN):
                args = self._arguments()
                return Call(
                    namespace=None,
                    name=name,
                    args=args,
                    line=token.line,
                    column=token.column,
                )
            return Identifier(name=name, line=token.line, column=token.column)
        if self._match(TokenType.LBRACKET):
            items = []
            if not self._check(TokenType.RBRACKET):
                while True:
                    items.append(self._expression())
                    if not self._match(TokenType.COMMA):
                        break
            self._expect(
                TokenType.RBRACKET, "Expected ']' to close the list literal."
            )
            return ListLiteral(
                items=items, line=token.line, column=token.column
            )
        if self._match(TokenType.LPAREN):
            expr = self._expression()
            self._expect(
                TokenType.RPAREN, "Expected ')' after the parenthesised expression."
            )
            return expr

        if token.type is TokenType.EOF:
            self.diagnostics.error(
                MTX_UNEXPECTED_EOF,
                "Unexpected end of file: an expression was expected.",
                line=token.line,
                column=token.column,
            )
            raise ParseError()
        self._error(
            token,
            MTX_UNEXPECTED_TOKEN,
            f"Unexpected {describe(token)}: expected an expression.",
            suggestion="Expressions are values, calls, or parenthesised expressions.",
        )

    def _arguments(self):
        args = []
        if not self._check(TokenType.RPAREN):
            while True:
                args.append(self._expression())
                if not self._match(TokenType.COMMA):
                    break
        self._expect(
            TokenType.RPAREN,
            "Expected ')' after the argument list.",
            suggestion="Separate arguments with ','.",
        )
        return args


def parse(
    tokens: list[Token],
    file: str = "<source>",
    diagnostics: DiagnosticBag | None = None,
) -> Program:
    """Convenience wrapper around :class:`Parser`."""
    return Parser(tokens, file=file, diagnostics=diagnostics).parse()
