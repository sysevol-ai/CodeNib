# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Defaults the ``codenib threads`` options show, apart from the modules
that use them: building the CLI parser then loads neither the context
server (tree-sitter, rich) nor the agent loop."""

DEFAULT_BUDGET = 3000
DEFAULT_CODE_BUDGET = 1500
DEFAULT_MAX_RUNS = 10
