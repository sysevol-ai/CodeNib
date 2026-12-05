# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""sdebench support: the memory corpus CodeNib indexes, and result analysis.

sdebench (hindsightai/hindsight-datasets) asks an agent to fix a bug the way an
earlier decision requires, with the decision in a past conversation or commit
among decoys; its harness (hindsightai/agent-memory-benchmark) runs the agent
and grades it with hidden tests, feeding failures back as corrections. This
package does not run that harness. :mod:`.corpus` writes a task's memory corpus
as Claude Code session files for the ``codenib`` arm, and :mod:`.results` reads
the harness's ``result.json`` files and compares two arms task by task.
"""
