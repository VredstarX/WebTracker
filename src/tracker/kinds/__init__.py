"""The source kinds. To add one, write a module next to these and add a line below.

See base.py for the functions a kind module provides.
"""

from tracker.kinds import class_schedule, github, html, pdf

KINDS = {
    "html": html,
    "pdf": pdf,
    "github": github,
    "class_schedule": class_schedule,
}
