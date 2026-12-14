"""Reviewed by PDF page and source name, deliberately independent of proposed mappings."""

from .model import FL, FRUIT


def scenarios(digest):
    if digest == FRUIT:
        return [
            (
                "Orchard",
                {"q0": "Apple", "q1": "Pear"},
                {(1, "fruit_one"): "Apple", (1, "fruit_two"): "Pear"},
            ),
            ("New list", {"q0": "Orange"}, {(1, "fruit_one"): "Orange"}),
        ]
    if digest != FL:
        return []
    cases = []
    for name, email, box, key in [
        ("Alex Example", "alex@example.com", "mailed", "q18"),
        ("Robin Sample", "robin@example.com", "e-mailed", "q17"),
    ]:
        answers = {
            "q4": name,
            "q14": email,
            "q21": "07/08/2026",
            key: True,
            "qhelp": False,
        }
        expected = {
            (3, "Petitioner Name"): name,
            (3, "Petitioner Full Legal Name"): name,
            (4, "Petitioner printed name"): name,
            (3, "Primary E-mail Address"): email,
            (4, "E-mail Address of Petitioner"): email,
            (4, "Date number 1"): "07/08/2026",
            (4, box): True,
        }
        cases.append((name, answers, expected))
    return cases
