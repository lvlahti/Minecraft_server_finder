"""Two-step confirmation for actions that reset an entire set of values."""

from tkinter import messagebox


def confirm_reset(parent, question):
    if not messagebox.askyesno("Confirm action", question, parent=parent, default="no", icon="warning"):
        return False
    return messagebox.askyesno("Final confirmation", "Apply this change now?",
                               parent=parent, default="no", icon="warning")
