"""Tkinter GUI for db2bibtex (stdlib only)."""

from __future__ import annotations

import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from db2bibtex import __version__
from db2bibtex.compare import find_missing, write_missing
from db2bibtex.exporter import (
    DEFAULT_DRIVER,
    PyodbcMissingError,
    QueryFileMissingError,
    load_config,
    run_export,
    save_config,
)
from db2bibtex.zotero_author_complete import Config as FixAuthorsConfig
from db2bibtex.zotero_author_complete import ZoteroDepsMissingError
from db2bibtex.zotero_author_complete import load_config as load_zotero_config
from db2bibtex.zotero_author_complete import run as run_fix_authors
from db2bibtex.zotero_author_complete import save_config as save_zotero_config
from db2bibtex.zotero_item_type_fix import Config as FixItemTypesConfig
from db2bibtex.zotero_item_type_fix import DEFAULT_QUERY_FILE as ITEM_TYPE_DEFAULT_QUERY_FILE
from db2bibtex.zotero_item_type_fix import ZoteroDepsMissingError as ItemTypeZoteroDepsMissingError
from db2bibtex.zotero_item_type_fix import run as run_fix_item_types
from db2bibtex.zotero_sync import DEFAULT_BEFORE_YEAR as SYNC_DEFAULT_BEFORE_YEAR
from db2bibtex.zotero_sync import DEFAULT_QUERY_FILE as SYNC_DEFAULT_QUERY_FILE
from db2bibtex.zotero_sync import Config as SyncConfig
from db2bibtex.zotero_sync import ZoteroDepsMissingError as SyncZoteroDepsMissingError
from db2bibtex.zotero_sync import run as run_sync
from db2bibtex.edi_zotero import DEFAULT_AUDIT_PATH as EDI_DEFAULT_AUDIT_PATH
from db2bibtex.edi_zotero import DEFAULT_SCOPE as EDI_DEFAULT_SCOPE
from db2bibtex.edi_zotero import Config as EdiConfig
from db2bibtex.edi_zotero import load_config as load_edi_config
from db2bibtex.edi_zotero import run as run_edi

ABOUT_TEXT = (
    "db2bibtex {version}\n\n"
    "Export Published H.J. Andrews Experimental Forest / LTER publications "
    "from SQL Server to BibTeX for import into Zotero.\n\n"
    "This material is based upon work supported by the H.J. Andrews "
    "Experimental Forest and Long Term Ecological Research (LTER) program "
    "under the NSF grant LTER8 DEB-2025755."
)


class App(tk.Tk):
    """Main application window."""

    def __init__(self) -> None:
        super().__init__()
        self.title("db2bibtex")
        self.resizable(True, True)

        self._log_queue: "queue.Queue[str]" = queue.Queue()
        self._worker_thread: threading.Thread | None = None

        self._compare_log_queue: "queue.Queue[str]" = queue.Queue()
        self._compare_worker_thread: threading.Thread | None = None

        self._fix_log_queue: "queue.Queue[str]" = queue.Queue()
        self._fix_worker_thread: threading.Thread | None = None

        self._item_type_log_queue: "queue.Queue[str]" = queue.Queue()
        self._item_type_worker_thread: threading.Thread | None = None

        self._sync_log_queue: "queue.Queue[str]" = queue.Queue()
        self._sync_worker_thread: threading.Thread | None = None

        self._edi_log_queue: "queue.Queue[str]" = queue.Queue()
        self._edi_worker_thread: threading.Thread | None = None

        self.server_var = tk.StringVar()
        self.database_var = tk.StringVar()
        self.driver_var = tk.StringVar(value=DEFAULT_DRIVER)
        self.query_file_var = tk.StringVar()
        self.trusted_var = tk.BooleanVar(value=False)
        self.username_var = tk.StringVar()
        self.password_var = tk.StringVar()
        self.show_password_var = tk.BooleanVar(value=False)
        self.before_year_var = tk.IntVar(value=1980)
        self.output_var = tk.StringVar(value="publications_before_1980.bib")

        self.backup_var = tk.StringVar()
        self.library_var = tk.StringVar()
        self.compare_output_var = tk.StringVar(value="missing_from_library.bib")

        self.zotero_library_id_var = tk.StringVar()
        self.zotero_library_type_var = tk.StringVar(value="group")
        self.zotero_api_key_var = tk.StringVar()
        self.show_api_key_var = tk.BooleanVar(value=False)
        self.crossref_mailto_var = tk.StringVar()
        self.fix_collection_var = tk.StringVar()
        self.fix_live_var = tk.BooleanVar(value=False)
        self.fix_audit_path_var = tk.StringVar(value="zotero_author_complete_audit.xlsx")
        self.fix_rate_limit_var = tk.DoubleVar(value=0.5)

        self.item_type_query_file_var = tk.StringVar(value=ITEM_TYPE_DEFAULT_QUERY_FILE)
        self.item_type_collection_var = tk.StringVar()
        self.item_type_live_var = tk.BooleanVar(value=False)
        self.item_type_audit_path_var = tk.StringVar(value="zotero_item_type_fix_audit.xlsx")

        self.sync_query_file_var = tk.StringVar(value=SYNC_DEFAULT_QUERY_FILE)
        self.sync_before_year_var = tk.IntVar(value=SYNC_DEFAULT_BEFORE_YEAR)
        self.sync_collection_var = tk.StringVar()
        self.sync_fix_authors_var = tk.BooleanVar(value=True)
        self.sync_limit_var = tk.StringVar()
        self.sync_live_var = tk.BooleanVar(value=False)
        self.sync_audit_path_var = tk.StringVar(value="zotero_sync_audit.xlsx")

        self.edi_scope_var = tk.StringVar(value=EDI_DEFAULT_SCOPE)
        self.edi_collection_var = tk.StringVar()
        self.edi_limit_var = tk.StringVar()
        self.edi_live_var = tk.BooleanVar(value=False)
        self.edi_audit_path_var = tk.StringVar(value=EDI_DEFAULT_AUDIT_PATH)

        self._build_menu()

        self.notebook = ttk.Notebook(self)
        self.notebook.grid(row=0, column=0, sticky="nsew")
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)

        self.export_tab = ttk.Frame(self.notebook)
        self.export_tab.columnconfigure(0, weight=1)
        self.export_tab.rowconfigure(1, weight=1)
        self.notebook.add(self.export_tab, text="Export")

        self.compare_tab = ttk.Frame(self.notebook)
        self.compare_tab.columnconfigure(0, weight=1)
        self.compare_tab.rowconfigure(1, weight=1)
        self.notebook.add(self.compare_tab, text="Compare")

        self.fix_tab = ttk.Frame(self.notebook)
        self.fix_tab.columnconfigure(0, weight=1)
        self.fix_tab.rowconfigure(1, weight=1)
        self.notebook.add(self.fix_tab, text="Fix Authors")

        self.item_type_tab = ttk.Frame(self.notebook)
        self.item_type_tab.columnconfigure(0, weight=1)
        self.item_type_tab.rowconfigure(1, weight=1)
        self.notebook.add(self.item_type_tab, text="Fix Item Types")

        self.sync_tab = ttk.Frame(self.notebook)
        self.sync_tab.columnconfigure(0, weight=1)
        self.sync_tab.rowconfigure(1, weight=1)
        self.notebook.add(self.sync_tab, text="Sync")

        self.edi_tab = ttk.Frame(self.notebook)
        self.edi_tab.columnconfigure(0, weight=1)
        self.edi_tab.rowconfigure(1, weight=1)
        self.notebook.add(self.edi_tab, text="EDI Datasets")

        self._build_export_form()
        self._build_export_log_pane()
        self._build_compare_form()
        self._build_compare_log_pane()
        self._build_fix_form()
        self._build_fix_log_pane()
        self._build_item_type_form()
        self._build_item_type_log_pane()
        self._build_sync_form()
        self._build_sync_log_pane()
        self._build_edi_form()
        self._build_edi_log_pane()

        self.on_trusted_toggle()

        self.after(100, self._poll_queue)
        self.after(100, self._poll_compare_queue)
        self.after(100, self._poll_fix_queue)
        self.after(100, self._poll_item_type_queue)
        self.after(100, self._poll_sync_queue)
        self.after(100, self._poll_edi_queue)

    # ------------------------------------------------------------------
    # Construction
    # ------------------------------------------------------------------
    def _build_menu(self) -> None:
        menubar = tk.Menu(self)

        file_menu = tk.Menu(menubar, tearoff=0)
        file_menu.add_command(label="Load Config...", command=self.on_load_config)
        file_menu.add_command(label="Save Config...", command=self.on_save_config)
        file_menu.add_separator()
        file_menu.add_command(label="Quit", command=self.destroy)
        menubar.add_cascade(label="File", menu=file_menu)

        help_menu = tk.Menu(menubar, tearoff=0)
        help_menu.add_command(label="About", command=self.show_about)
        menubar.add_cascade(label="Help", menu=help_menu)

        self.config(menu=menubar)

    def _build_export_form(self) -> None:
        frame = ttk.Frame(self.export_tab, padding=10)
        frame.grid(row=0, column=0, sticky="nsew")

        row = 0
        ttk.Label(frame, text="Server").grid(row=row, column=0, sticky="w")
        ttk.Entry(frame, textvariable=self.server_var, width=40).grid(row=row, column=1, sticky="ew")
        row += 1

        ttk.Label(frame, text="Database").grid(row=row, column=0, sticky="w")
        ttk.Entry(frame, textvariable=self.database_var, width=40).grid(row=row, column=1, sticky="ew")
        row += 1

        ttk.Label(frame, text="Driver").grid(row=row, column=0, sticky="w")
        ttk.Entry(frame, textvariable=self.driver_var, width=40).grid(row=row, column=1, sticky="ew")
        row += 1

        ttk.Label(frame, text="Query file").grid(row=row, column=0, sticky="w")
        qf_frame = ttk.Frame(frame)
        qf_frame.grid(row=row, column=1, sticky="ew")
        ttk.Entry(qf_frame, textvariable=self.query_file_var, width=32).pack(
            side="left", fill="x", expand=True
        )
        ttk.Button(qf_frame, text="Browse...", command=self.on_browse_query_file).pack(side="left")
        row += 1

        self.trusted_check = ttk.Checkbutton(
            frame,
            text="Use Windows trusted connection",
            variable=self.trusted_var,
            command=self.on_trusted_toggle,
        )
        self.trusted_check.grid(row=row, column=0, columnspan=2, sticky="w")
        row += 1

        ttk.Label(frame, text="Username").grid(row=row, column=0, sticky="w")
        self.username_entry = ttk.Entry(frame, textvariable=self.username_var, width=40)
        self.username_entry.grid(row=row, column=1, sticky="ew")
        row += 1

        ttk.Label(frame, text="Password").grid(row=row, column=0, sticky="w")
        pw_frame = ttk.Frame(frame)
        pw_frame.grid(row=row, column=1, sticky="ew")
        self.password_entry = ttk.Entry(pw_frame, textvariable=self.password_var, show="*", width=32)
        self.password_entry.pack(side="left", fill="x", expand=True)
        self.show_password_check = ttk.Checkbutton(
            pw_frame, text="Show", variable=self.show_password_var, command=self.on_show_password_toggle
        )
        self.show_password_check.pack(side="left")
        row += 1

        ttk.Label(frame, text="Before year").grid(row=row, column=0, sticky="w")
        ttk.Spinbox(
            frame, from_=1800, to=2100, textvariable=self.before_year_var, width=10
        ).grid(row=row, column=1, sticky="w")
        row += 1

        ttk.Label(frame, text="Output file").grid(row=row, column=0, sticky="w")
        out_frame = ttk.Frame(frame)
        out_frame.grid(row=row, column=1, sticky="ew")
        ttk.Entry(out_frame, textvariable=self.output_var, width=32).pack(side="left", fill="x", expand=True)
        ttk.Button(out_frame, text="Browse...", command=self.on_browse_output).pack(side="left")
        row += 1

        self.run_button = ttk.Button(frame, text="Run Export", command=self.on_run_export)
        self.run_button.grid(row=row, column=0, columnspan=2, pady=(10, 0))
        row += 1

        self.progress = ttk.Progressbar(frame, mode="indeterminate")
        self.progress.grid(row=row, column=0, columnspan=2, sticky="ew", pady=(5, 0))

        frame.columnconfigure(1, weight=1)

    def _build_export_log_pane(self) -> None:
        log_frame = ttk.Frame(self.export_tab, padding=(10, 0, 10, 10))
        log_frame.grid(row=1, column=0, sticky="nsew")

        self.log_text = tk.Text(log_frame, height=10, state="disabled", wrap="word")
        scrollbar = ttk.Scrollbar(log_frame, command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=scrollbar.set)
        self.log_text.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

    def _build_compare_form(self) -> None:
        frame = ttk.Frame(self.compare_tab, padding=10)
        frame.grid(row=0, column=0, sticky="nsew")

        row = 0
        ttk.Label(frame, text="Backup file").grid(row=row, column=0, sticky="w")
        backup_frame = ttk.Frame(frame)
        backup_frame.grid(row=row, column=1, sticky="ew")
        ttk.Entry(backup_frame, textvariable=self.backup_var, width=32).pack(
            side="left", fill="x", expand=True
        )
        ttk.Button(backup_frame, text="Browse...", command=self.on_browse_backup).pack(side="left")
        row += 1

        ttk.Label(frame, text="Library export file").grid(row=row, column=0, sticky="w")
        library_frame = ttk.Frame(frame)
        library_frame.grid(row=row, column=1, sticky="ew")
        ttk.Entry(library_frame, textvariable=self.library_var, width=32).pack(
            side="left", fill="x", expand=True
        )
        ttk.Button(library_frame, text="Browse...", command=self.on_browse_library).pack(side="left")
        row += 1

        ttk.Label(frame, text="Output file").grid(row=row, column=0, sticky="w")
        compare_out_frame = ttk.Frame(frame)
        compare_out_frame.grid(row=row, column=1, sticky="ew")
        ttk.Entry(compare_out_frame, textvariable=self.compare_output_var, width=32).pack(
            side="left", fill="x", expand=True
        )
        ttk.Button(
            compare_out_frame, text="Browse...", command=self.on_browse_compare_output
        ).pack(side="left")
        row += 1

        self.compare_run_button = ttk.Button(
            frame, text="Run Comparison", command=self.on_run_compare
        )
        self.compare_run_button.grid(row=row, column=0, columnspan=2, pady=(10, 0))
        row += 1

        self.compare_progress = ttk.Progressbar(frame, mode="indeterminate")
        self.compare_progress.grid(row=row, column=0, columnspan=2, sticky="ew", pady=(5, 0))

        frame.columnconfigure(1, weight=1)

    def _build_compare_log_pane(self) -> None:
        log_frame = ttk.Frame(self.compare_tab, padding=(10, 0, 10, 10))
        log_frame.grid(row=1, column=0, sticky="nsew")

        self.compare_log_text = tk.Text(log_frame, height=10, state="disabled", wrap="word")
        scrollbar = ttk.Scrollbar(log_frame, command=self.compare_log_text.yview)
        self.compare_log_text.configure(yscrollcommand=scrollbar.set)
        self.compare_log_text.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

    def _build_fix_form(self) -> None:
        frame = ttk.Frame(self.fix_tab, padding=10)
        frame.grid(row=0, column=0, sticky="nsew")

        row = 0
        ttk.Label(frame, text="Zotero library ID").grid(row=row, column=0, sticky="w")
        ttk.Entry(frame, textvariable=self.zotero_library_id_var, width=40).grid(
            row=row, column=1, sticky="ew"
        )
        row += 1

        ttk.Label(frame, text="Library type").grid(row=row, column=0, sticky="w")
        ttk.Combobox(
            frame,
            textvariable=self.zotero_library_type_var,
            values=["group", "user"],
            state="readonly",
            width=10,
        ).grid(row=row, column=1, sticky="w")
        row += 1

        ttk.Label(frame, text="Zotero API key").grid(row=row, column=0, sticky="w")
        api_key_frame = ttk.Frame(frame)
        api_key_frame.grid(row=row, column=1, sticky="ew")
        self.api_key_entry = ttk.Entry(
            api_key_frame, textvariable=self.zotero_api_key_var, show="*", width=32
        )
        self.api_key_entry.pack(side="left", fill="x", expand=True)
        ttk.Checkbutton(
            api_key_frame, text="Show", variable=self.show_api_key_var, command=self.on_show_api_key_toggle
        ).pack(side="left")
        row += 1

        ttk.Label(frame, text="CrossRef mailto").grid(row=row, column=0, sticky="w")
        ttk.Entry(frame, textvariable=self.crossref_mailto_var, width=40).grid(
            row=row, column=1, sticky="ew"
        )
        row += 1

        ttk.Label(frame, text="Collection (optional)").grid(row=row, column=0, sticky="w")
        ttk.Entry(frame, textvariable=self.fix_collection_var, width=40).grid(
            row=row, column=1, sticky="ew"
        )
        row += 1
        ttk.Label(
            frame,
            text="Recommended for a first run: restrict to one collection before the whole library.",
            font=("TkDefaultFont", 8),
            foreground="gray40",
        ).grid(row=row, column=0, columnspan=2, sticky="w")
        row += 1

        ttk.Label(frame, text="Audit output (.xlsx)").grid(row=row, column=0, sticky="w")
        audit_frame = ttk.Frame(frame)
        audit_frame.grid(row=row, column=1, sticky="ew")
        ttk.Entry(audit_frame, textvariable=self.fix_audit_path_var, width=32).pack(
            side="left", fill="x", expand=True
        )
        ttk.Button(audit_frame, text="Browse...", command=self.on_browse_audit_path).pack(side="left")
        row += 1

        ttk.Label(frame, text="CrossRef rate limit (sec)").grid(row=row, column=0, sticky="w")
        ttk.Spinbox(
            frame, from_=0, to=10, increment=0.1, textvariable=self.fix_rate_limit_var, width=10
        ).grid(row=row, column=1, sticky="w")
        row += 1

        ttk.Checkbutton(
            frame,
            text="Apply changes live (default: dry-run, no writes to Zotero)",
            variable=self.fix_live_var,
        ).grid(row=row, column=0, columnspan=2, sticky="w")
        row += 1

        self.fix_run_button = ttk.Button(frame, text="Scan & Fix Authors", command=self.on_run_fix_authors)
        self.fix_run_button.grid(row=row, column=0, columnspan=2, pady=(10, 0))
        row += 1

        self.fix_progress = ttk.Progressbar(frame, mode="indeterminate")
        self.fix_progress.grid(row=row, column=0, columnspan=2, sticky="ew", pady=(5, 0))

        frame.columnconfigure(1, weight=1)

    def _build_fix_log_pane(self) -> None:
        log_frame = ttk.Frame(self.fix_tab, padding=(10, 0, 10, 10))
        log_frame.grid(row=1, column=0, sticky="nsew")

        self.fix_log_text = tk.Text(log_frame, height=10, state="disabled", wrap="word")
        scrollbar = ttk.Scrollbar(log_frame, command=self.fix_log_text.yview)
        self.fix_log_text.configure(yscrollcommand=scrollbar.set)
        self.fix_log_text.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

    def _build_item_type_form(self) -> None:
        """Database and Zotero fields here share the same tk.Variables as
        the Export and Fix Authors tabs (Server/Database/Driver/trusted/
        username/password, Library ID/type/API key) -- one Load/Save Config
        keeps every tab in sync, same as the other tabs already do for their
        own overlapping fields."""
        frame = ttk.Frame(self.item_type_tab, padding=10)
        frame.grid(row=0, column=0, sticky="nsew")

        row = 0
        ttk.Label(frame, text="Server").grid(row=row, column=0, sticky="w")
        ttk.Entry(frame, textvariable=self.server_var, width=40).grid(row=row, column=1, sticky="ew")
        row += 1

        ttk.Label(frame, text="Database").grid(row=row, column=0, sticky="w")
        ttk.Entry(frame, textvariable=self.database_var, width=40).grid(row=row, column=1, sticky="ew")
        row += 1

        ttk.Label(frame, text="Driver").grid(row=row, column=0, sticky="w")
        ttk.Entry(frame, textvariable=self.driver_var, width=40).grid(row=row, column=1, sticky="ew")
        row += 1

        ttk.Label(frame, text="Lookup query file").grid(row=row, column=0, sticky="w")
        qf_frame = ttk.Frame(frame)
        qf_frame.grid(row=row, column=1, sticky="ew")
        ttk.Entry(qf_frame, textvariable=self.item_type_query_file_var, width=32).pack(
            side="left", fill="x", expand=True
        )
        ttk.Button(qf_frame, text="Browse...", command=self.on_browse_item_type_query_file).pack(
            side="left"
        )
        row += 1

        self.item_type_trusted_check = ttk.Checkbutton(
            frame,
            text="Use Windows trusted connection",
            variable=self.trusted_var,
            command=self.on_trusted_toggle,
        )
        self.item_type_trusted_check.grid(row=row, column=0, columnspan=2, sticky="w")
        row += 1

        ttk.Label(frame, text="Username").grid(row=row, column=0, sticky="w")
        self.item_type_username_entry = ttk.Entry(frame, textvariable=self.username_var, width=40)
        self.item_type_username_entry.grid(row=row, column=1, sticky="ew")
        row += 1

        ttk.Label(frame, text="Password").grid(row=row, column=0, sticky="w")
        pw_frame = ttk.Frame(frame)
        pw_frame.grid(row=row, column=1, sticky="ew")
        self.item_type_password_entry = ttk.Entry(
            pw_frame, textvariable=self.password_var, show="*", width=32
        )
        self.item_type_password_entry.pack(side="left", fill="x", expand=True)
        ttk.Checkbutton(
            pw_frame, text="Show", variable=self.show_password_var, command=self.on_show_password_toggle
        ).pack(side="left")
        row += 1

        ttk.Separator(frame, orient="horizontal").grid(
            row=row, column=0, columnspan=2, sticky="ew", pady=6
        )
        row += 1

        ttk.Label(frame, text="Zotero library ID").grid(row=row, column=0, sticky="w")
        ttk.Entry(frame, textvariable=self.zotero_library_id_var, width=40).grid(
            row=row, column=1, sticky="ew"
        )
        row += 1

        ttk.Label(frame, text="Library type").grid(row=row, column=0, sticky="w")
        ttk.Combobox(
            frame,
            textvariable=self.zotero_library_type_var,
            values=["group", "user"],
            state="readonly",
            width=10,
        ).grid(row=row, column=1, sticky="w")
        row += 1

        ttk.Label(frame, text="Zotero API key").grid(row=row, column=0, sticky="w")
        api_key_frame = ttk.Frame(frame)
        api_key_frame.grid(row=row, column=1, sticky="ew")
        self.item_type_api_key_entry = ttk.Entry(
            api_key_frame, textvariable=self.zotero_api_key_var, show="*", width=32
        )
        self.item_type_api_key_entry.pack(side="left", fill="x", expand=True)
        ttk.Checkbutton(
            api_key_frame, text="Show", variable=self.show_api_key_var, command=self.on_show_api_key_toggle
        ).pack(side="left")
        row += 1

        ttk.Separator(frame, orient="horizontal").grid(
            row=row, column=0, columnspan=2, sticky="ew", pady=6
        )
        row += 1

        ttk.Label(frame, text="Collection (optional)").grid(row=row, column=0, sticky="w")
        ttk.Entry(frame, textvariable=self.item_type_collection_var, width=40).grid(
            row=row, column=1, sticky="ew"
        )
        row += 1
        ttk.Label(
            frame,
            text="Recommended for a first run: restrict to one collection before the whole "
            "library. Without one, this has to scan every note in the library to match "
            "items back to the source database, which can take several minutes.",
            font=("TkDefaultFont", 8),
            foreground="gray40",
            wraplength=420,
            justify="left",
        ).grid(row=row, column=0, columnspan=2, sticky="w")
        row += 1

        ttk.Label(frame, text="Audit output (.xlsx)").grid(row=row, column=0, sticky="w")
        audit_frame = ttk.Frame(frame)
        audit_frame.grid(row=row, column=1, sticky="ew")
        ttk.Entry(audit_frame, textvariable=self.item_type_audit_path_var, width=32).pack(
            side="left", fill="x", expand=True
        )
        ttk.Button(audit_frame, text="Browse...", command=self.on_browse_item_type_audit_path).pack(
            side="left"
        )
        row += 1

        ttk.Checkbutton(
            frame,
            text="Apply changes live (default: dry-run, no writes to Zotero)",
            variable=self.item_type_live_var,
        ).grid(row=row, column=0, columnspan=2, sticky="w")
        row += 1

        self.item_type_run_button = ttk.Button(
            frame, text="Scan & Fix Item Types", command=self.on_run_fix_item_types
        )
        self.item_type_run_button.grid(row=row, column=0, columnspan=2, pady=(10, 0))
        row += 1

        self.item_type_progress = ttk.Progressbar(frame, mode="indeterminate")
        self.item_type_progress.grid(row=row, column=0, columnspan=2, sticky="ew", pady=(5, 0))

        frame.columnconfigure(1, weight=1)

    def _build_item_type_log_pane(self) -> None:
        log_frame = ttk.Frame(self.item_type_tab, padding=(10, 0, 10, 10))
        log_frame.grid(row=1, column=0, sticky="nsew")

        self.item_type_log_text = tk.Text(log_frame, height=10, state="disabled", wrap="word")
        scrollbar = ttk.Scrollbar(log_frame, command=self.item_type_log_text.yview)
        self.item_type_log_text.configure(yscrollcommand=scrollbar.set)
        self.item_type_log_text.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

    def _build_sync_form(self) -> None:
        """Sync reuses the database and Zotero connection fields from the
        Export and Fix Authors tabs (same tk.Variables, filled by Load
        Config) -- only sync-specific options live here."""
        frame = ttk.Frame(self.sync_tab, padding=10)
        frame.grid(row=0, column=0, sticky="nsew")

        row = 0
        ttk.Label(
            frame,
            text="Creates missing database records in Zotero with the correct item type, "
            "updates changed ones (database fields win), adopts matching Zotero-only "
            "items, and reports the rest. Never deletes anything. Uses the database "
            "settings from the Export tab and the Zotero settings from the Fix Authors "
            "tab (File > Load Config fills both).",
            wraplength=460,
            justify="left",
        ).grid(row=row, column=0, columnspan=2, sticky="w", pady=(0, 6))
        row += 1

        ttk.Label(frame, text="Query file").grid(row=row, column=0, sticky="w")
        qf_frame = ttk.Frame(frame)
        qf_frame.grid(row=row, column=1, sticky="ew")
        ttk.Entry(qf_frame, textvariable=self.sync_query_file_var, width=32).pack(
            side="left", fill="x", expand=True
        )
        ttk.Button(qf_frame, text="Browse...", command=self.on_browse_sync_query_file).pack(side="left")
        row += 1

        ttk.Label(frame, text="Before year").grid(row=row, column=0, sticky="w")
        ttk.Spinbox(frame, from_=1900, to=2100, textvariable=self.sync_before_year_var, width=8).grid(
            row=row, column=1, sticky="w"
        )
        row += 1

        ttk.Label(frame, text="Collection for new items (optional)").grid(row=row, column=0, sticky="w")
        ttk.Entry(frame, textvariable=self.sync_collection_var, width=40).grid(row=row, column=1, sticky="ew")
        row += 1

        ttk.Label(frame, text="Write at most (optional)").grid(row=row, column=0, sticky="w")
        ttk.Entry(frame, textvariable=self.sync_limit_var, width=8).grid(row=row, column=1, sticky="w")
        row += 1

        ttk.Checkbutton(
            frame,
            text="Look up full author lists by DOI for 'et al.' records",
            variable=self.sync_fix_authors_var,
        ).grid(row=row, column=0, columnspan=2, sticky="w")
        row += 1

        ttk.Label(frame, text="Audit output (.xlsx)").grid(row=row, column=0, sticky="w")
        audit_frame = ttk.Frame(frame)
        audit_frame.grid(row=row, column=1, sticky="ew")
        ttk.Entry(audit_frame, textvariable=self.sync_audit_path_var, width=32).pack(
            side="left", fill="x", expand=True
        )
        ttk.Button(audit_frame, text="Browse...", command=self.on_browse_sync_audit_path).pack(side="left")
        row += 1

        ttk.Checkbutton(
            frame,
            text="Apply changes live (default: dry-run, no writes to Zotero)",
            variable=self.sync_live_var,
        ).grid(row=row, column=0, columnspan=2, sticky="w")
        row += 1

        self.sync_run_button = ttk.Button(frame, text="Sync with Database", command=self.on_run_sync)
        self.sync_run_button.grid(row=row, column=0, columnspan=2, pady=(10, 0))
        row += 1

        self.sync_progress = ttk.Progressbar(frame, mode="indeterminate")
        self.sync_progress.grid(row=row, column=0, columnspan=2, sticky="ew", pady=(5, 0))

        frame.columnconfigure(1, weight=1)

    def _build_sync_log_pane(self) -> None:
        log_frame = ttk.Frame(self.sync_tab, padding=(10, 0, 10, 10))
        log_frame.grid(row=1, column=0, sticky="nsew")

        self.sync_log_text = tk.Text(log_frame, height=10, state="disabled", wrap="word")
        scrollbar = ttk.Scrollbar(log_frame, command=self.sync_log_text.yview)
        self.sync_log_text.configure(yscrollcommand=scrollbar.set)
        self.sync_log_text.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

    def _build_edi_form(self) -> None:
        """EDI Datasets reuses the Zotero connection fields from the Fix
        Authors tab (same tk.Variables, filled by Load Config); it needs no
        database connection."""
        frame = ttk.Frame(self.edi_tab, padding=10)
        frame.grid(row=0, column=0, sticky="nsew")

        row = 0
        ttk.Label(
            frame,
            text="Harvests the site's EDI data package DOIs (via DataCite) into Zotero as "
            "Dataset items, one per package on its newest revision, and checks the harvest "
            "against EDI's own package list. EDI wins for the fields it owns. Never deletes "
            "anything. Uses the Zotero settings from the Fix Authors tab (File > Load Config "
            "fills them).",
            wraplength=460,
            justify="left",
        ).grid(row=row, column=0, columnspan=2, sticky="w", pady=(0, 6))
        row += 1

        ttk.Label(frame, text="EDI scope").grid(row=row, column=0, sticky="w")
        ttk.Entry(frame, textvariable=self.edi_scope_var, width=20).grid(row=row, column=1, sticky="w")
        row += 1

        ttk.Label(frame, text="Collection name (optional, created if missing)").grid(row=row, column=0, sticky="w")
        ttk.Entry(frame, textvariable=self.edi_collection_var, width=40).grid(row=row, column=1, sticky="ew")
        row += 1

        ttk.Label(frame, text="Write at most (optional)").grid(row=row, column=0, sticky="w")
        ttk.Entry(frame, textvariable=self.edi_limit_var, width=8).grid(row=row, column=1, sticky="w")
        row += 1

        ttk.Label(frame, text="Audit output (.xlsx)").grid(row=row, column=0, sticky="w")
        audit_frame = ttk.Frame(frame)
        audit_frame.grid(row=row, column=1, sticky="ew")
        ttk.Entry(audit_frame, textvariable=self.edi_audit_path_var, width=32).pack(
            side="left", fill="x", expand=True
        )
        ttk.Button(audit_frame, text="Browse...", command=self.on_browse_edi_audit_path).pack(side="left")
        row += 1

        ttk.Checkbutton(
            frame,
            text="Apply changes live (default: dry-run, no writes to Zotero)",
            variable=self.edi_live_var,
        ).grid(row=row, column=0, columnspan=2, sticky="w")
        row += 1

        self.edi_run_button = ttk.Button(frame, text="Harvest EDI Datasets", command=self.on_run_edi)
        self.edi_run_button.grid(row=row, column=0, columnspan=2, pady=(10, 0))
        row += 1

        self.edi_progress = ttk.Progressbar(frame, mode="indeterminate")
        self.edi_progress.grid(row=row, column=0, columnspan=2, sticky="ew", pady=(5, 0))

        frame.columnconfigure(1, weight=1)

    def _build_edi_log_pane(self) -> None:
        log_frame = ttk.Frame(self.edi_tab, padding=(10, 0, 10, 10))
        log_frame.grid(row=1, column=0, sticky="nsew")

        self.edi_log_text = tk.Text(log_frame, height=10, state="disabled", wrap="word")
        scrollbar = ttk.Scrollbar(log_frame, command=self.edi_log_text.yview)
        self.edi_log_text.configure(yscrollcommand=scrollbar.set)
        self.edi_log_text.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

    # ------------------------------------------------------------------
    # Interactive logic -- Export tab
    # ------------------------------------------------------------------
    def on_trusted_toggle(self) -> None:
        """Enable/disable username+password fields (Export and Fix Item
        Types tabs both show them, bound to the same shared variables)
        based on trusted-connection state."""
        state = "disabled" if self.trusted_var.get() else "normal"
        self.username_entry.configure(state=state)
        self.password_entry.configure(state=state)
        self.item_type_username_entry.configure(state=state)
        self.item_type_password_entry.configure(state=state)

    def on_show_password_toggle(self) -> None:
        """Toggle password field masking on every tab showing it."""
        show = "" if self.show_password_var.get() else "*"
        self.password_entry.configure(show=show)
        self.item_type_password_entry.configure(show=show)

    def on_browse_output(self) -> None:
        path = filedialog.asksaveasfilename(
            defaultextension=".bib",
            filetypes=[("BibTeX files", "*.bib"), ("All files", "*.*")],
            initialfile=self.output_var.get(),
        )
        if path:
            self.output_var.set(path)

    def on_browse_query_file(self) -> None:
        path = filedialog.askopenfilename(
            filetypes=[("SQL files", "*.sql"), ("All files", "*.*")],
            initialfile=self.query_file_var.get(),
        )
        if path:
            self.query_file_var.set(path)

    def on_load_config(self) -> None:
        path = filedialog.askopenfilename(filetypes=[("Config files", "*.ini"), ("All files", "*.*")])
        if not path:
            return
        try:
            self.load_config_from_path(path)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("Load Config Failed", str(exc))

    def load_config_from_path(self, path: str) -> None:
        """Load an .ini config file into the form fields (Export tab's
        [Database]/[Driver] sections and Fix Authors' [Zotero]/[CrossRef]
        sections, if present -- both features can share one file)."""
        cfg = load_config(path)
        if cfg.get("server"):
            self.server_var.set(cfg["server"])
        if cfg.get("database"):
            self.database_var.set(cfg["database"])
        if cfg.get("driver"):
            self.driver_var.set(cfg["driver"])
        if cfg.get("uid"):
            self.username_var.set(cfg["uid"])
        if cfg.get("pwd"):
            self.password_var.set(cfg["pwd"])
        self.trusted_var.set(not bool(cfg.get("uid")))
        self.on_trusted_toggle()

        zcfg = load_zotero_config(path)
        if zcfg.get("library_id"):
            self.zotero_library_id_var.set(zcfg["library_id"])
        if zcfg.get("library_type"):
            self.zotero_library_type_var.set(zcfg["library_type"])
        if zcfg.get("api_key"):
            self.zotero_api_key_var.set(zcfg["api_key"])
        if zcfg.get("crossref_mailto"):
            self.crossref_mailto_var.set(zcfg["crossref_mailto"])

        ecfg = load_edi_config(path)
        if ecfg.get("scope"):
            self.edi_scope_var.set(ecfg["scope"])
        if ecfg.get("collection_name"):
            self.edi_collection_var.set(ecfg["collection_name"])

    def on_save_config(self) -> None:
        path = filedialog.asksaveasfilename(
            defaultextension=".ini", filetypes=[("Config files", "*.ini"), ("All files", "*.*")]
        )
        if not path:
            return
        secrets_present = (
            self.password_var.get() and not self.trusted_var.get()
        ) or self.zotero_api_key_var.get()
        if secrets_present:
            if not messagebox.askyesno(
                "Save Plaintext Secrets?",
                "This will write your database password and/or Zotero API "
                "key to disk in plaintext.\n\nContinue?",
            ):
                return
        try:
            self.save_config_to_path(path)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("Save Config Failed", str(exc))

    def save_config_to_path(self, path: str) -> None:
        """Save the current form fields (Export tab and Fix Authors tab) to
        an .ini config file."""
        save_config(
            path,
            server=self.server_var.get(),
            database=self.database_var.get(),
            driver=self.driver_var.get(),
            uid=None if self.trusted_var.get() else self.username_var.get(),
            pwd=None if self.trusted_var.get() else self.password_var.get(),
            trust_server_certificate=True,
        )
        save_zotero_config(
            path,
            library_id=self.zotero_library_id_var.get().strip(),
            library_type=self.zotero_library_type_var.get().strip(),
            api_key=self.zotero_api_key_var.get(),
            crossref_mailto=self.crossref_mailto_var.get().strip(),
        )

    def show_about(self) -> None:
        messagebox.showinfo("About db2bibtex", ABOUT_TEXT.format(version=__version__))

    def on_run_export(self) -> None:
        """Validate inputs and launch the export on a background thread."""
        server = self.server_var.get().strip()
        if not server:
            messagebox.showerror("Missing Server", "Please enter a database server.")
            return

        database = self.database_var.get().strip()
        if not database:
            messagebox.showerror("Missing Database", "Please enter a database name.")
            return

        query_file = self.query_file_var.get().strip()
        if not query_file:
            messagebox.showerror(
                "Missing Query File",
                "Please choose a query file (copy query.sql.example to "
                "query.sql and adapt it, then Browse to it here).",
            )
            return

        if self._worker_thread and self._worker_thread.is_alive():
            messagebox.showwarning("Export Running", "An export is already in progress.")
            return

        kwargs = dict(
            server=server,
            database=database,
            before_year=self.before_year_var.get(),
            output_path=self.output_var.get().strip()
            or f"publications_before_{self.before_year_var.get()}.bib",
            driver=self.driver_var.get().strip() or DEFAULT_DRIVER,
            trusted_connection=self.trusted_var.get(),
            uid=None if self.trusted_var.get() else self.username_var.get().strip(),
            pwd=None if self.trusted_var.get() else self.password_var.get(),
            trust_server_certificate=True,
            query_file=query_file,
        )

        self.run_button.configure(state="disabled")
        self.progress.start(10)
        self._worker_thread = threading.Thread(target=self._run_worker, kwargs=kwargs, daemon=True)
        self._worker_thread.start()

    def _run_worker(self, **kwargs) -> None:
        """Runs in a background thread: performs the export, logs via the queue."""
        try:
            result = run_export(progress_callback=self._log_queue.put, **kwargs)
            self._log_queue.put(
                f"DONE: wrote {result.entries_written} entries to {result.output_path}"
            )
        except PyodbcMissingError as exc:
            self._log_queue.put(f"ERROR: {exc}")
        except QueryFileMissingError as exc:
            self._log_queue.put(f"ERROR: {exc}")
        except Exception as exc:  # noqa: BLE001 -- surfaced to the user, not swallowed
            self._log_queue.put(f"ERROR: export failed: {exc}")
        finally:
            self._log_queue.put("__EXPORT_FINISHED__")

    def _poll_queue(self) -> None:
        """Drain the log queue into the log pane; reschedules itself via after()."""
        try:
            while True:
                msg = self._log_queue.get_nowait()
                if msg == "__EXPORT_FINISHED__":
                    self.run_button.configure(state="normal")
                    self.progress.stop()
                    continue
                self._append_log(msg)
                if msg.startswith("ERROR:"):
                    messagebox.showerror("Export Failed", msg[len("ERROR: ") :])
        except queue.Empty:
            pass
        self.after(100, self._poll_queue)

    def _append_log(self, msg: str) -> None:
        self.log_text.configure(state="normal")
        self.log_text.insert("end", msg + "\n")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    # ------------------------------------------------------------------
    # Interactive logic -- Compare tab
    # ------------------------------------------------------------------
    def on_browse_backup(self) -> None:
        path = filedialog.askopenfilename(
            filetypes=[("BibTeX files", "*.bib"), ("All files", "*.*")],
            initialfile=self.backup_var.get(),
        )
        if path:
            self.backup_var.set(path)

    def on_browse_library(self) -> None:
        path = filedialog.askopenfilename(
            filetypes=[("BibTeX files", "*.bib"), ("All files", "*.*")],
            initialfile=self.library_var.get(),
        )
        if path:
            self.library_var.set(path)

    def on_browse_compare_output(self) -> None:
        path = filedialog.asksaveasfilename(
            defaultextension=".bib",
            filetypes=[("BibTeX files", "*.bib"), ("All files", "*.*")],
            initialfile=self.compare_output_var.get(),
        )
        if path:
            self.compare_output_var.set(path)

    def on_run_compare(self) -> None:
        """Validate inputs and launch the comparison on a background thread."""
        backup = self.backup_var.get().strip()
        if not backup:
            messagebox.showerror("Missing Backup File", "Please choose a database backup .bib file.")
            return

        library = self.library_var.get().strip()
        if not library:
            messagebox.showerror(
                "Missing Library File", "Please choose a Zotero library export .bib file."
            )
            return

        if self._compare_worker_thread and self._compare_worker_thread.is_alive():
            messagebox.showwarning("Comparison Running", "A comparison is already in progress.")
            return

        output = self.compare_output_var.get().strip() or "missing_from_library.bib"

        self.compare_run_button.configure(state="disabled")
        self.compare_progress.start(10)
        self._compare_worker_thread = threading.Thread(
            target=self._run_compare_worker,
            kwargs=dict(backup=backup, library=library, output=output),
            daemon=True,
        )
        self._compare_worker_thread.start()

    def _run_compare_worker(self, backup: str, library: str, output: str) -> None:
        """Runs in a background thread: performs the comparison, logs via the queue."""
        try:
            missing_ids, backup_ids, library_ids, backup_unparsed = find_missing(backup, library)
            write_missing(missing_ids, backup_ids, output, backup, library)
            self._compare_log_queue.put(
                f"Backup: {len(backup_ids)} entries with a parseable publication_id "
                f"({len(backup_unparsed)} without)"
            )
            self._compare_log_queue.put(
                f"Library: {len(library_ids)} entries with a parseable publication_id"
            )
            self._compare_log_queue.put(
                f"Missing from library: {len(missing_ids)} entries -> wrote {output}"
            )
            if backup_unparsed:
                self._compare_log_queue.put(
                    f"WARNING: {len(backup_unparsed)} backup entries had no parseable "
                    "publication_id and were skipped (not counted, not written)"
                )
            self._compare_log_queue.put(f"DONE: wrote {output}")
        except FileNotFoundError as exc:
            self._compare_log_queue.put(f"ERROR: {exc}")
        except Exception as exc:  # noqa: BLE001 -- surfaced to the user, not swallowed
            self._compare_log_queue.put(f"ERROR: comparison failed: {exc}")
        finally:
            self._compare_log_queue.put("__COMPARE_FINISHED__")

    def _poll_compare_queue(self) -> None:
        """Drain the compare log queue into the compare log pane; reschedules via after()."""
        try:
            while True:
                msg = self._compare_log_queue.get_nowait()
                if msg == "__COMPARE_FINISHED__":
                    self.compare_run_button.configure(state="normal")
                    self.compare_progress.stop()
                    continue
                self._append_compare_log(msg)
                if msg.startswith("ERROR:"):
                    messagebox.showerror("Comparison Failed", msg[len("ERROR: ") :])
        except queue.Empty:
            pass
        self.after(100, self._poll_compare_queue)

    def _append_compare_log(self, msg: str) -> None:
        self.compare_log_text.configure(state="normal")
        self.compare_log_text.insert("end", msg + "\n")
        self.compare_log_text.see("end")
        self.compare_log_text.configure(state="disabled")

    # ------------------------------------------------------------------
    # Interactive logic -- Fix Authors tab
    # ------------------------------------------------------------------
    def on_show_api_key_toggle(self) -> None:
        """Toggle Zotero API key field masking on every tab showing it."""
        show = "" if self.show_api_key_var.get() else "*"
        self.api_key_entry.configure(show=show)
        self.item_type_api_key_entry.configure(show=show)

    def on_browse_audit_path(self) -> None:
        path = filedialog.asksaveasfilename(
            defaultextension=".xlsx",
            filetypes=[("Excel workbook", "*.xlsx"), ("All files", "*.*")],
            initialfile=self.fix_audit_path_var.get(),
        )
        if path:
            self.fix_audit_path_var.set(path)

    def on_run_fix_authors(self) -> None:
        """Validate inputs and launch the fix-authors scan on a background thread."""
        library_id = self.zotero_library_id_var.get().strip()
        if not library_id:
            messagebox.showerror("Missing Library ID", "Please enter a Zotero library ID.")
            return

        library_type = self.zotero_library_type_var.get().strip()
        if not library_type:
            messagebox.showerror("Missing Library Type", "Please choose a library type.")
            return

        api_key = self.zotero_api_key_var.get().strip()
        if not api_key:
            messagebox.showerror("Missing API Key", "Please enter a Zotero API key.")
            return

        crossref_mailto = self.crossref_mailto_var.get().strip()
        if not crossref_mailto:
            messagebox.showerror(
                "Missing CrossRef Mailto", "Please enter an email address for CrossRef's polite pool."
            )
            return

        if self._fix_worker_thread and self._fix_worker_thread.is_alive():
            messagebox.showwarning("Scan Running", "A fix-authors scan is already in progress.")
            return

        collection = self.fix_collection_var.get().strip() or None
        live = self.fix_live_var.get()

        if live:
            if collection:
                warning = (
                    "This will write changes to your live Zotero library "
                    f"(collection {collection}).\n\nContinue?"
                )
            else:
                warning = (
                    "This will write changes across your ENTIRE live Zotero "
                    "library -- no collection restriction is set.\n\n"
                    "Recommended: test on one collection first (fill in the "
                    "Collection field) before running across the whole "
                    "library.\n\nContinue anyway?"
                )
            if not messagebox.askyesno("Apply Live Changes?", warning):
                return

        cfg = FixAuthorsConfig(
            library_id=library_id,
            library_type=library_type,
            api_key=api_key,
            crossref_mailto=crossref_mailto,
            dry_run=not live,
            audit_path=self.fix_audit_path_var.get().strip() or "zotero_author_complete_audit.xlsx",
            collection_key=collection,
            crossref_rate_limit_sec=self.fix_rate_limit_var.get(),
        )

        self.fix_run_button.configure(state="disabled")
        self.fix_progress.start(10)
        self._fix_worker_thread = threading.Thread(
            target=self._run_fix_worker, kwargs=dict(cfg=cfg), daemon=True
        )
        self._fix_worker_thread.start()

    def _run_fix_worker(self, cfg: FixAuthorsConfig) -> None:
        """Runs in a background thread: performs the scan/fix, logs via the queue."""
        try:
            result = run_fix_authors(cfg, progress_callback=self._fix_log_queue.put)
            self._fix_log_queue.put(
                f"DONE: wrote audit log ({len(result.rows)} rows) to {cfg.audit_path}"
            )
        except ZoteroDepsMissingError as exc:
            self._fix_log_queue.put(f"ERROR: {exc}")
        except Exception as exc:  # noqa: BLE001 -- surfaced to the user, not swallowed
            self._fix_log_queue.put(f"ERROR: fix-authors run failed: {exc}")
        finally:
            self._fix_log_queue.put("__FIX_FINISHED__")

    def _poll_fix_queue(self) -> None:
        """Drain the fix-authors log queue into its log pane; reschedules via after()."""
        try:
            while True:
                msg = self._fix_log_queue.get_nowait()
                if msg == "__FIX_FINISHED__":
                    self.fix_run_button.configure(state="normal")
                    self.fix_progress.stop()
                    continue
                self._append_fix_log(msg)
                if msg.startswith("ERROR:"):
                    messagebox.showerror("Fix Authors Failed", msg[len("ERROR: ") :])
        except queue.Empty:
            pass
        self.after(100, self._poll_fix_queue)

    def _append_fix_log(self, msg: str) -> None:
        self.fix_log_text.configure(state="normal")
        self.fix_log_text.insert("end", msg + "\n")
        self.fix_log_text.see("end")
        self.fix_log_text.configure(state="disabled")

    # ------------------------------------------------------------------
    # Interactive logic -- Fix Item Types tab
    # ------------------------------------------------------------------
    def on_browse_item_type_query_file(self) -> None:
        path = filedialog.askopenfilename(
            filetypes=[("SQL files", "*.sql"), ("All files", "*.*")],
            initialfile=self.item_type_query_file_var.get(),
        )
        if path:
            self.item_type_query_file_var.set(path)

    def on_browse_item_type_audit_path(self) -> None:
        path = filedialog.asksaveasfilename(
            defaultextension=".xlsx",
            filetypes=[("Excel workbook", "*.xlsx"), ("All files", "*.*")],
            initialfile=self.item_type_audit_path_var.get(),
        )
        if path:
            self.item_type_audit_path_var.set(path)

    def on_run_fix_item_types(self) -> None:
        """Validate inputs and launch the fix-item-types scan on a background thread."""
        server = self.server_var.get().strip()
        if not server:
            messagebox.showerror("Missing Server", "Please enter a database server.")
            return

        database = self.database_var.get().strip()
        if not database:
            messagebox.showerror("Missing Database", "Please enter a database name.")
            return

        query_file = self.item_type_query_file_var.get().strip() or ITEM_TYPE_DEFAULT_QUERY_FILE

        library_id = self.zotero_library_id_var.get().strip()
        if not library_id:
            messagebox.showerror("Missing Library ID", "Please enter a Zotero library ID.")
            return

        library_type = self.zotero_library_type_var.get().strip()
        if not library_type:
            messagebox.showerror("Missing Library Type", "Please choose a library type.")
            return

        api_key = self.zotero_api_key_var.get().strip()
        if not api_key:
            messagebox.showerror("Missing API Key", "Please enter a Zotero API key.")
            return

        if self._item_type_worker_thread and self._item_type_worker_thread.is_alive():
            messagebox.showwarning("Scan Running", "A fix-item-types scan is already in progress.")
            return

        collection = self.item_type_collection_var.get().strip() or None
        live = self.item_type_live_var.get()

        if live:
            if collection:
                warning = (
                    "This will write changes to your live Zotero library "
                    f"(collection {collection}).\n\nContinue?"
                )
            else:
                warning = (
                    "This will write changes across your ENTIRE live Zotero "
                    "library -- no collection restriction is set.\n\n"
                    "Recommended: test on one collection first (fill in the "
                    "Collection field) before running across the whole "
                    "library.\n\nContinue anyway?"
                )
            if not messagebox.askyesno("Apply Live Changes?", warning):
                return
        elif not collection:
            self._append_item_type_log(
                "Note: no collection set -- this dry-run will scan the whole library "
                "and can take several minutes."
            )

        trusted = self.trusted_var.get()
        cfg = FixItemTypesConfig(
            library_id=library_id,
            library_type=library_type,
            api_key=api_key,
            server=server,
            database=database,
            driver=self.driver_var.get().strip() or DEFAULT_DRIVER,
            uid=None if trusted else self.username_var.get().strip(),
            pwd=None if trusted else self.password_var.get(),
            trusted_connection=trusted,
            trust_server_certificate=True,
            query_file=query_file,
            dry_run=not live,
            audit_path=self.item_type_audit_path_var.get().strip() or "zotero_item_type_fix_audit.xlsx",
            collection_key=collection,
        )

        self.item_type_run_button.configure(state="disabled")
        self.item_type_progress.start(10)
        self._item_type_worker_thread = threading.Thread(
            target=self._run_item_type_worker, kwargs=dict(cfg=cfg), daemon=True
        )
        self._item_type_worker_thread.start()

    def _run_item_type_worker(self, cfg: FixItemTypesConfig) -> None:
        """Runs in a background thread: performs the scan/fix, logs via the queue."""
        try:
            result = run_fix_item_types(cfg, progress_callback=self._item_type_log_queue.put)
            self._item_type_log_queue.put(
                f"DONE: wrote audit log ({len(result.rows)} rows) to {cfg.audit_path}"
            )
        except ItemTypeZoteroDepsMissingError as exc:
            self._item_type_log_queue.put(f"ERROR: {exc}")
        except PyodbcMissingError as exc:
            self._item_type_log_queue.put(f"ERROR: {exc}")
        except QueryFileMissingError as exc:
            self._item_type_log_queue.put(f"ERROR: {exc}")
        except Exception as exc:  # noqa: BLE001 -- surfaced to the user, not swallowed
            self._item_type_log_queue.put(f"ERROR: fix-item-types run failed: {exc}")
        finally:
            self._item_type_log_queue.put("__ITEM_TYPE_FINISHED__")

    def _poll_item_type_queue(self) -> None:
        """Drain the fix-item-types log queue into its log pane; reschedules via after()."""
        try:
            while True:
                msg = self._item_type_log_queue.get_nowait()
                if msg == "__ITEM_TYPE_FINISHED__":
                    self.item_type_run_button.configure(state="normal")
                    self.item_type_progress.stop()
                    continue
                self._append_item_type_log(msg)
                if msg.startswith("ERROR:"):
                    messagebox.showerror("Fix Item Types Failed", msg[len("ERROR: ") :])
        except queue.Empty:
            pass
        self.after(100, self._poll_item_type_queue)

    def _append_item_type_log(self, msg: str) -> None:
        self.item_type_log_text.configure(state="normal")
        self.item_type_log_text.insert("end", msg + "\n")
        self.item_type_log_text.see("end")
        self.item_type_log_text.configure(state="disabled")


    # ------------------------------------------------------------------
    # Interactive logic -- Sync tab
    # ------------------------------------------------------------------
    def on_browse_sync_query_file(self) -> None:
        path = filedialog.askopenfilename(
            filetypes=[("SQL files", "*.sql"), ("All files", "*.*")],
            initialfile=self.sync_query_file_var.get(),
        )
        if path:
            self.sync_query_file_var.set(path)

    def on_browse_sync_audit_path(self) -> None:
        path = filedialog.asksaveasfilename(
            defaultextension=".xlsx",
            filetypes=[("Excel workbook", "*.xlsx"), ("All files", "*.*")],
            initialfile=self.sync_audit_path_var.get(),
        )
        if path:
            self.sync_audit_path_var.set(path)

    def on_run_sync(self) -> None:
        """Validate inputs and launch the sync on a background thread."""
        required = [
            ("Server", self.server_var.get().strip()),
            ("Database", self.database_var.get().strip()),
            ("Zotero library ID", self.zotero_library_id_var.get().strip()),
            ("Library type", self.zotero_library_type_var.get().strip()),
            ("Zotero API key", self.zotero_api_key_var.get().strip()),
        ]
        missing = [name for name, value in required if not value]
        if missing:
            messagebox.showerror(
                "Missing Settings",
                f"Missing: {', '.join(missing)}.\n\nFill them in on the Export / Fix Authors "
                "tabs, or use File > Load Config.",
            )
            return

        try:
            before_year = int(self.sync_before_year_var.get())
        except (tk.TclError, ValueError):
            messagebox.showerror("Invalid Year", "Before year must be a whole number.")
            return

        limit_text = self.sync_limit_var.get().strip()
        if limit_text and not limit_text.isdigit():
            messagebox.showerror("Invalid Limit", "Write at most must be a whole number (or empty).")
            return
        limit = int(limit_text) if limit_text else None

        if self._sync_worker_thread and self._sync_worker_thread.is_alive():
            messagebox.showwarning("Sync Running", "A sync is already in progress.")
            return

        live = self.sync_live_var.get()
        if live and not messagebox.askyesno(
            "Apply Live Changes?",
            "This will create and update items in your live Zotero library"
            + (f" (at most {limit})" if limit else "")
            + ".\n\nReview a dry-run audit first. Continue?",
        ):
            return

        trusted = self.trusted_var.get()
        cfg = SyncConfig(
            library_id=self.zotero_library_id_var.get().strip(),
            library_type=self.zotero_library_type_var.get().strip(),
            api_key=self.zotero_api_key_var.get().strip(),
            server=self.server_var.get().strip(),
            database=self.database_var.get().strip(),
            driver=self.driver_var.get().strip() or DEFAULT_DRIVER,
            uid=None if trusted else self.username_var.get().strip(),
            pwd=None if trusted else self.password_var.get(),
            trusted_connection=trusted,
            query_file=self.sync_query_file_var.get().strip() or SYNC_DEFAULT_QUERY_FILE,
            before_year=before_year,
            crossref_mailto=self.crossref_mailto_var.get().strip() or None,
            fix_authors=self.sync_fix_authors_var.get(),
            dry_run=not live,
            audit_path=self.sync_audit_path_var.get().strip() or "zotero_sync_audit.xlsx",
            collection_key=self.sync_collection_var.get().strip() or None,
            limit=limit,
        )

        self.sync_run_button.configure(state="disabled")
        self.sync_progress.start(10)
        self._sync_worker_thread = threading.Thread(
            target=self._run_sync_worker, kwargs=dict(cfg=cfg), daemon=True
        )
        self._sync_worker_thread.start()

    def _run_sync_worker(self, cfg: SyncConfig) -> None:
        """Runs in a background thread: performs the sync, logs via the queue."""
        try:
            plan = run_sync(cfg, progress_callback=self._sync_log_queue.put)
            self._sync_log_queue.put(f"DONE: {plan.counts()} -- audit in {cfg.audit_path}")
        except (SyncZoteroDepsMissingError, PyodbcMissingError, QueryFileMissingError) as exc:
            self._sync_log_queue.put(f"ERROR: {exc}")
        except Exception as exc:  # noqa: BLE001 -- surfaced to the user, not swallowed
            self._sync_log_queue.put(f"ERROR: sync failed: {exc}")
        finally:
            self._sync_log_queue.put("__SYNC_FINISHED__")

    def _poll_sync_queue(self) -> None:
        """Drain the sync log queue into its log pane; reschedules via after()."""
        try:
            while True:
                msg = self._sync_log_queue.get_nowait()
                if msg == "__SYNC_FINISHED__":
                    self.sync_run_button.configure(state="normal")
                    self.sync_progress.stop()
                    continue
                self._append_sync_log(msg)
                if msg.startswith("ERROR:"):
                    messagebox.showerror("Sync Failed", msg[len("ERROR: ") :])
        except queue.Empty:
            pass
        self.after(100, self._poll_sync_queue)

    def _append_sync_log(self, msg: str) -> None:
        self.sync_log_text.configure(state="normal")
        self.sync_log_text.insert("end", msg + "\n")
        self.sync_log_text.see("end")
        self.sync_log_text.configure(state="disabled")

    # ------------------------------------------------------------------
    # Interactive logic -- EDI Datasets tab
    # ------------------------------------------------------------------
    def on_browse_edi_audit_path(self) -> None:
        path = filedialog.asksaveasfilename(
            defaultextension=".xlsx",
            filetypes=[("Excel workbook", "*.xlsx"), ("All files", "*.*")],
            initialfile=self.edi_audit_path_var.get(),
        )
        if path:
            self.edi_audit_path_var.set(path)

    def on_run_edi(self) -> None:
        """Validate inputs and launch the EDI harvest on a background thread."""
        library_id = self.zotero_library_id_var.get().strip()
        library_type = self.zotero_library_type_var.get().strip()
        required = [
            ("Zotero library ID", library_id),
            ("Library type", library_type),
            ("Zotero API key", self.zotero_api_key_var.get().strip()),
            ("EDI scope", self.edi_scope_var.get().strip()),
        ]
        missing = [name for name, value in required if not value]
        if missing:
            messagebox.showerror(
                "Missing Settings",
                f"Missing: {', '.join(missing)}.\n\nFill in the Zotero settings on the Fix "
                "Authors tab, or use File > Load Config.",
            )
            return

        limit_text = self.edi_limit_var.get().strip()
        if limit_text and not limit_text.isdigit():
            messagebox.showerror("Invalid Limit", "Write at most must be a whole number (or empty).")
            return
        limit = int(limit_text) if limit_text else None

        if self._edi_worker_thread and self._edi_worker_thread.is_alive():
            messagebox.showwarning("Harvest Running", "An EDI harvest is already in progress.")
            return

        live = self.edi_live_var.get()
        if live and not messagebox.askyesno(
            "Apply Live Changes?",
            f"This will create and update Dataset items in Zotero {library_type} library "
            f"{library_id}" + (f" (at most {limit})" if limit else "")
            + ".\n\nReview a dry-run audit first. Continue?",
        ):
            return

        cfg = EdiConfig(
            library_id=library_id,
            library_type=library_type,
            api_key=self.zotero_api_key_var.get().strip(),
            scope=self.edi_scope_var.get().strip(),
            dry_run=not live,
            audit_path=self.edi_audit_path_var.get().strip() or EDI_DEFAULT_AUDIT_PATH,
            collection_name=self.edi_collection_var.get().strip() or None,
            limit=limit,
        )

        self.edi_run_button.configure(state="disabled")
        self.edi_progress.start(10)
        self._edi_worker_thread = threading.Thread(
            target=self._run_edi_worker, kwargs=dict(cfg=cfg), daemon=True
        )
        self._edi_worker_thread.start()

    def _run_edi_worker(self, cfg: EdiConfig) -> None:
        """Runs in a background thread: performs the harvest, logs via the queue."""
        try:
            plan = run_edi(cfg, progress_callback=self._edi_log_queue.put)
            self._edi_log_queue.put(f"DONE: {plan.counts()} -- audit in {cfg.audit_path}")
        except Exception as exc:  # noqa: BLE001 -- surfaced to the user, not swallowed
            self._edi_log_queue.put(f"ERROR: EDI harvest failed: {exc}")
        finally:
            self._edi_log_queue.put("__EDI_FINISHED__")

    def _poll_edi_queue(self) -> None:
        """Drain the EDI log queue into its log pane; reschedules via after()."""
        try:
            while True:
                msg = self._edi_log_queue.get_nowait()
                if msg == "__EDI_FINISHED__":
                    self.edi_run_button.configure(state="normal")
                    self.edi_progress.stop()
                    continue
                self._append_edi_log(msg)
                if msg.startswith("ERROR:"):
                    messagebox.showerror("EDI Harvest Failed", msg[len("ERROR: "):])
        except queue.Empty:
            pass
        self.after(100, self._poll_edi_queue)

    def _append_edi_log(self, msg: str) -> None:
        self.edi_log_text.configure(state="normal")
        self.edi_log_text.insert("end", msg + "\n")
        self.edi_log_text.see("end")
        self.edi_log_text.configure(state="disabled")


def main() -> None:
    """GUI entry point."""
    app = App()
    app.mainloop()


if __name__ == "__main__":
    main()
