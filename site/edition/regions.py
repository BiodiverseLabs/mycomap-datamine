"""The regions an edition can hold, each with the number it has in datamine.sqlite and in the files of public.py.

A number is never given to another region, because older editions keep theirs. Counts of sequences and reads are never added across
regions that overlap: the ones with a third entry lie inside the region it names. The windows of 18S and 28S are in sequences/windows.py.
"""
#          number, locus, inside
REGIONS = {
    "ITS1": (1, "ITS", None),
    "ITS2": (2, "ITS", None),
    "18S_V2": (3, "18S", None),
    "18S_V4": (4, "18S", None),
    "18S_V5": (5, "18S", None),
    "18S_V5S": (6, "18S", "18S_V5"),
    "18S_V7V8": (7, "18S", None),
    "18S_V9": (8, "18S", None),
    "28S_D1": (9, "28S", None),
    "28S_D2": (10, "28S", None),
    "28S_AGF": (11, "28S", "28S_D2"),
}
NUMBERS = {name: number for name, (number, _, _) in REGIONS.items()}
ITS = ("ITS1", "ITS2")


def number_of(column):
    """SQL for the number of the region named in a column, or null."""
    return f"case {column}::varchar " + " ".join(f"when '{name}' then {n}" for name, n in NUMBERS.items()) + " end"
