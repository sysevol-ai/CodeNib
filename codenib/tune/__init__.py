# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Making one kernel faster: why it is slow, what was tried, which to keep.

``launch``  how the kernel is called, on what data, and what counts as right
``build``   the kernel and the code of its chip, compiled into one library
``worker``  a process that runs one library and dies with it
``judge``   turns between two versions, and what they show
``lens``    where the time goes: computing, waiting for memory, by line
``loop``    a thread's kernel, from its first measurement to the kept version
``cli``     what the agent runs
"""
