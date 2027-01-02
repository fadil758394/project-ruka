"""Native controls only. No owner actions are exported to the web page."""
from datetime import datetime, timezone
import json
import threading
import shutil
import traceback

from tools import friends


def owner_menu(window):
    if not friends.is_owner():
        return []
    from webview.menu import Menu, MenuAction

    def open_library():
        from System import Action
        from System.Windows.Forms import MessageBox

        def show():
            try:
                show_library(window.native)
            except Exception:
                traceback.print_exc()
                MessageBox.Show(window.native, "Owner access unavailable. Check your account and local library.", "Project Ruka")

        window.native.BeginInvoke(Action(show))

    return [Menu("Owner", [MenuAction("Private library", open_library)])]


def show_library(parent):
    friends.require_owner()
    from System import Action
    from System.Drawing import Size, Font
    import System.Windows.Forms as ui

    dialog = ui.Form()
    dialog.Text = "Project Ruka | Private library"
    dialog.StartPosition = ui.FormStartPosition.CenterParent
    dialog.FormBorderStyle = ui.FormBorderStyle.FixedDialog
    dialog.MaximizeBox = dialog.MinimizeBox = False
    dialog.ShowInTaskbar = False
    dialog.Font = Font("Segoe UI", 10.0)
    dialog.ClientSize = Size(710, 595)

    def add(control, x, y, width, height, text=""):
        control.SetBounds(x, y, width, height)
        if text:
            control.Text = text
        dialog.Controls.Add(control)
        return control

    add(ui.Label(), 18, 14, 676, 46,
        "Select tracks and edit shared titles. Anyone with the code can save the instrumental and included extras. Original audio and vocal recordings stay local.")
    grid = add(ui.DataGridView(), 18, 65, 672, 190)
    grid.AllowUserToAddRows = grid.AllowUserToDeleteRows = False
    grid.RowHeadersVisible = False
    grid.EditMode = ui.DataGridViewEditMode.EditOnEnter
    grid.MultiSelect = False
    for col, name, width in [(ui.DataGridViewCheckBoxColumn(), "Share", 80),
                             (ui.DataGridViewTextBoxColumn(), "Shared title", 355),
                             (ui.DataGridViewTextBoxColumn(), "Available extras", 190)]:
        col.HeaderText = name
        col.Width = width
        col.SortMode = ui.DataGridViewColumnSortMode.NotSortable
        grid.Columns.Add(col)
    grid.Columns[2].ReadOnly = True
    tracks = list(friends.completed_tracks())
    for title, path in tracks:
        row = grid.Rows[grid.Rows.Add()]
        row.Cells[0].Value = False
        row.Cells[1].Value = title
        available = []
        if (path.parent / "lyrics.lrc").is_file():
            available.append("LRC")
        if (path.parent / "vocals.wav").is_file():
            available.append("Pitch source")
        row.Cells[2].Value = " + ".join(available) or "Instrumental only"
    lyrics = add(ui.CheckBox(), 18, 255, 225, 32, "Include saved timed lyrics")
    guide = add(ui.CheckBox(), 250, 255, 420, 32, "Include pitch guide from vocals")
    lyrics.Checked = True
    guide.Enabled = guide.Checked = bool(shutil.which("node"))
    if not guide.Enabled:
        guide.Text = "Guide unavailable (owner needs Node.js)"
    publish = add(ui.Button(), 18, 295, 275, 38, "Create and copy 7-day code")
    publish.Enabled = bool(tracks)
    status = add(ui.Label(), 308, 300, 380, 42, "" if tracks else "Process a local track first.")
    add(ui.Label(), 18, 345, 670, 26, "Existing invites and stored copies")
    invites = add(ui.ListBox(), 18, 375, 672, 90)
    groups = []
    copy_code = add(ui.Button(), 18, 472, 175, 35, "Copy code")
    revoke = add(ui.Button(), 205, 472, 268, 35, "Revoke and delete shared copies")
    add(ui.Label(), 18, 518, 665, 56,
        "Expiry stops new access but leaves stored copies until you revoke. Cached and saved copies may remain. Send codes privately and clear your clipboard after sharing.")

    def refresh():
        invites.Items.Clear()
        groups.clear()
        for record in sorted(friends.KEYS.glob("invite-*.json")):
            data = json.loads(record.read_text())
            group = record.stem[7:]
            groups.append(group)
            invites.Items.Add(f"{group[:8]}     {data['count']} tracks     expires {data['expires'][:16]} UTC")
        copy_code.Enabled = revoke.Enabled = bool(groups)

    def confirm(text):
        return ui.MessageBox.Show(dialog, text, "Private library", ui.MessageBoxButtons.YesNo,
                                  ui.MessageBoxIcon.Question, ui.MessageBoxDefaultButton.Button2) == ui.DialogResult.Yes

    def run(task):
        dialog.ControlBox = False
        lyrics.Enabled = guide.Enabled = False
        grid.Enabled = invites.Enabled = publish.Enabled = copy_code.Enabled = revoke.Enabled = False
        status.Text = "Updating private storage..."

        def work():
            result = None
            try:
                result = task()
            except Exception as exc:
                print("Owner action failed:", type(exc).__name__)

            def finish():
                dialog.ControlBox = True
                grid.Enabled = invites.Enabled = lyrics.Enabled = True
                guide.Enabled = bool(shutil.which("node"))
                publish.Enabled = bool(tracks)
                refresh()
                if result is None:
                    status.Text = "Check your files, connection and owner setup."
                elif result is True:
                    status.Text = "Shared copies removed."
                else:
                    group, code = result
                    try:
                        ui.Clipboard.SetText(code)
                        status.Text = f"Code copied for invite {group[:8]}."
                    except Exception:
                        status.Text = f"Clipboard busy. Select {group[:8]} and retry Copy code."
                    for row in grid.Rows:
                        row.Cells[0].Value = False

            dialog.BeginInvoke(Action(finish))

        threading.Thread(target=work).start()

    def create(sender, event):
        grid.EndEdit()
        selected = [(str(row.Cells[1].Value or "").strip()[:120], tracks[row.Index][1])
                    for row in grid.Rows if row.Cells[0].Value]
        if not selected or any(not title for title, _ in selected):
            status.Text = "Check Share and enter a title for each track."
            return
        with_lyrics, with_guide = lyrics.Checked, guide.Checked
        extras = []
        if with_lyrics:
            extras.append("timed lyrics")
        if with_guide:
            extras.append("pitch notes")
        details = " Include available " + " and ".join(extras) + "." if extras else ""
        if confirm(f"Share {len(selected)} authorized instrumentals and titles for seven days?{details}"):
            run(lambda: friends.Library().create(selected, include_lyrics=with_lyrics, include_guide=with_guide))

    def remove(sender, event):
        if invites.SelectedIndex < 0:
            status.Text = "Select an invite first."
            return
        group = groups[invites.SelectedIndex]
        if confirm(f"Delete invite {group[:8]} and its shared copies? Local files will stay intact."):
            run(lambda: friends.Library().revoke(group) is None)

    def copy_existing(sender, event):
        if invites.SelectedIndex < 0:
            status.Text = "Select an invite first."
            return
        group = groups[invites.SelectedIndex]
        data = json.loads((friends.KEYS / f"invite-{group}.json").read_text())
        if datetime.fromisoformat(data["expires"]) <= datetime.now(timezone.utc):
            status.Text = "Expired. Create a new invite."
            return
        run(lambda: friends.Library().copy_code(group))

    copy_code.Click += copy_existing
    publish.Click += create
    revoke.Click += remove
    refresh()
    try:
        dialog.ShowDialog(parent)
    finally:
        dialog.Dispose()
