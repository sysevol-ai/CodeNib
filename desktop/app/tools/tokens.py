"""Write src/themes/tokens.css: the app's colours, frames and shadows."""

from pathlib import Path

# One hue for every neutral (240, the nib's side of grey) and even steps of
# lightness: the wells code stands in, the page, the sidebar a step above it,
# then what floats, what the pointer is on and what is chosen. The contrasts
# beside them are on the sheet.
PAPER = dict(
    desk="#0a0c0e",  # the wells code stands in: a step below the face, no hole
    sheet="#0f1214",  # the page, with its bars and panes
    well="#14181a",  # the sidebar, a field, a strip over code
    raised="#191c1f",  # menus, dialogs: what floats
    hover="#1e2225",
    plate="#252a2d",  # the chosen row
    linesoft="#24282b",  # 1.27, and 1.20 on the sidebar: inside a group
    line="#2e3437",  # 1.49, 1.41: between two parts of the window
    linestrong="#454b4f",  # 2.12, 2.02: around what floats or takes typing
    faint="#6c7378",  # 3.90: marks and placeholders, not words to read
    muted="#8f969b",  # 6.27
    ink2="#bbc0c4",  # 10.25
    ink="#e9ebee",  # 15.74
    nib="#3db8f0",  # 8.34
    nibsoft="rgba(61, 184, 240, 0.14)",
    nibline="#3db8f0",
    # Words that are selected, in a file, on a page and in a field: 1.71 on the
    # page, and ink on it is 9.19.
    select="#1c4052",
    nibink="#02111a",  # 8.48 on the nib: what stands on something lit
    # A key is neutral, as on an instrument: the one filled key of a page is
    # ink with the page's colour for its word. Colour is for readings and for
    # what is lit, never for a control at rest.
    primary="#e9ebee",
    primaryfg="#0f1214",
    primaryline="#e9ebee",
    primaryhover="#d2d4d7",
    danger="#f77172",  # 6.77
    ok="#5dd68f",  # 10.28
    warn="#f4be4f",  # 11.03
    docs="#5dcaa5",
    github="#afa9ec",
    mark="#f4be4f",
    markline="#ad8532",
    markbg="#2d2617",  # under a word found or noted: a comment on it is 4.62
    addbg="#132a1c",
    addfg="#75da9c",
    delbg="#371819",
    delfg="#f68482",
    frame="1px",
    box="1px",
    radius="6px",
    bar="36px",  # every bar and head of the window; a row is 28px
    framecolor="#2e3437",
    boxcolor="#373d41",
    shwindow="0 0 0 0.5px #000, 0 28px 80px rgba(0, 0, 0, 0.5)",
    shcard="0 12px 32px rgba(0, 0, 0, 0.5)",
    shbox="none",
    shboxhover="none",
    shboxpress="none",
    lift="0px",
    sink="0px",
    codebg="#0a0c0e",
    codehl="rgba(61, 184, 240, 0.12)",
    scheme="dark",
    a1="#ee7d48",
    a2="#3cc493",
    a3="#e2a530",
    a4="#ec77a0",
    a5="#ab9df5",
    anone="#8e949b",
    # The code under these words moved on since they were written. A fifth
    # signal, apart from the four states: it asks for a second reading, not
    # for an answer.
    changed="#ab9df5",
)


def chevron(colour: str) -> str:
    """The app's chevron as a picture, for what takes no element of ours.

    A native select has no place for an icon, and a summary's mark is a mask.
    It is lucide's chevron-down, with the stroke every icon has at 12px.
    """
    return (
        "url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' "
        "viewBox='0 0 24 24' fill='none' stroke-width='2.4' stroke-linecap='round' "
        f"stroke-linejoin='round' stroke='%23{colour.lstrip('#')}'%3E"
        "%3Cpath d='m6 9 6 6 6-6'/%3E%3C/svg%3E\")"
    )


def block(t: dict) -> str:
    v = {
        # Named design tokens
        "--desk": t["desk"],
        "--sheet": t["sheet"],
        "--well": t["well"],
        "--raised": t["raised"],
        "--hover": t["hover"],
        "--ink": t["ink"],
        "--ink-2": t["ink2"],
        "--muted-ink": t["muted"],
        "--line": t["line"],
        "--line-soft": t["linesoft"],
        "--line-strong": t["linestrong"],
        "--faint": t["faint"],
        "--plate": t["plate"],
        "--nib": t["nib"],
        "--nib-soft": t["nibsoft"],
        "--nib-line": t["nibline"],
        "--nib-ink": t["nibink"],
        "--select": t["select"],
        "--danger": t["danger"],
        "--ok": t["ok"],
        "--warn": t["warn"],
        "--docs": t["docs"],
        "--github": t["github"],
        "--mark": t["mark"],
        "--mark-line": t["markline"],
        "--mark-bg": t["markbg"],
        "--add-bg": t["addbg"],
        "--add-fg": t["addfg"],
        "--del-bg": t["delbg"],
        "--del-fg": t["delfg"],
        "--frame": t["frame"],
        "--box": t["box"],
        "--frame-color": t["framecolor"],
        "--box-color": t["boxcolor"],
        "--shadow-window": t["shwindow"],
        "--shadow-card": t["shcard"],
        "--shadow-box": t["shbox"],
        "--shadow-box-hover": t["shboxhover"],
        "--shadow-box-press": t["shboxpress"],
        "--lift": t["lift"],
        "--sink": t["sink"],
        "--code-bg": t["codebg"],
        "--code-hl": t["codehl"],
        "--radius": t["radius"],
        "--bar": t["bar"],
        # shadcn tokens, read from the named ones
        "--background": t["sheet"],
        "--foreground": t["ink"],
        "--card": t["raised"],
        "--card-foreground": t["ink"],
        "--popover": t["raised"],
        "--popover-foreground": t["ink"],
        "--primary": t["primary"],
        "--primary-foreground": t["primaryfg"],
        "--primary-line": t["primaryline"],
        "--primary-hover": t["primaryhover"],
        "--secondary": t["well"],
        "--secondary-foreground": t["ink"],
        "--muted": t["well"],
        "--muted-foreground": t["muted"],
        "--accent": t["hover"],
        "--accent-foreground": t["ink"],
        "--destructive": t["danger"],
        "--border": t["line"],
        "--input": t["line"],
        "--ring": t["ink2"],
        "--sidebar": t["well"],
        "--sidebar-foreground": t["ink2"],
        "--sidebar-primary": t["ink"],
        "--sidebar-primary-foreground": t["sheet"],
        "--sidebar-accent": t["hover"],
        "--sidebar-accent-foreground": t["ink"],
        "--sidebar-border": t["line"],
        "--sidebar-ring": t["ink2"],
        "--area-1": t["a1"],
        "--area-2": t["a2"],
        "--area-3": t["a3"],
        "--area-4": t["a4"],
        "--area-5": t["a5"],
        "--area-none": t["anone"],
        "--changed": t["changed"],
        "--chevron": chevron(t["muted"]),
        "color-scheme": t["scheme"],
    }
    return "\n".join(f"  {k}: {val};" for k, val in v.items())


css = (
    "/* Generated by tools/tokens.py: the app's one look, dark. */\n\n"
    f":root {{\n{block(PAPER)}\n}}\n"
)
Path(__file__).resolve().parents[1].joinpath("src/themes/tokens.css").write_text(css)
print(len(css.splitlines()), "lines")
