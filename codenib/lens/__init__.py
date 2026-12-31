# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Lenses: experiments that show what a chip does with a kernel.

The code of a kernel does not say where the hardware holds it up. A lens
runs the kernel under conditions that differ in one thing and reads the
answer off the change. See ``sweep.py``.
"""
