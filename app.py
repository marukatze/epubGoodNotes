#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Графический интерфейс для epubGoodNotes."""

from __future__ import annotations

import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk


APP_DIR = Path(__file__).resolve().parent

STAGES = [
    ("epub_notes.py", "1. Преобразование ссылок на примечания", "_popup"),
    ("merge_note_files.py", "2. Объединение отдельных файлов сносок", "_merged"),
    ("finalize_notes.py", "3. Подготовка всплывающих сносок для Kindle", "_kindle"),
]


class EpubGoodNotesApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("epubGoodNotes")
        self.root.geometry("760x650")
        self.root.minsize(650, 560)

        self.input_path = tk.StringVar()
        self.output_dir = tk.StringVar()
        self.stage_vars = [tk.BooleanVar(value=True) for _ in STAGES]

        self.messages: queue.Queue[tuple[str, str]] = queue.Queue()
        self.is_running = False

        self._configure_style()
        self._build_ui()
        self.root.after(100, self._process_messages)

    def _configure_style(self) -> None:
        style = ttk.Style()
        try:
            style.theme_use("vista")
        except tk.TclError:
            pass

        style.configure("Title.TLabel", font=("Segoe UI", 18, "bold"))
        style.configure("Subtitle.TLabel", font=("Segoe UI", 9))
        style.configure("Section.TLabelframe.Label", font=("Segoe UI", 10, "bold"))
        style.configure("Main.TButton", font=("Segoe UI", 10, "bold"), padding=8)
        style.configure("TButton", padding=5)

    def _build_ui(self) -> None:
        outer = ttk.Frame(self.root, padding=18)
        outer.pack(fill="both", expand=True)

        ttk.Label(outer, text="epubGoodNotes", style="Title.TLabel").pack(anchor="w")
        ttk.Label(
            outer,
            text="Обработка сносок и примечаний в EPUB-книгах",
            style="Subtitle.TLabel",
        ).pack(anchor="w", pady=(2, 16))

        files_frame = ttk.LabelFrame(
            outer, text="Файлы", padding=12, style="Section.TLabelframe"
        )
        files_frame.pack(fill="x", pady=(0, 12))
        files_frame.columnconfigure(0, weight=1)

        ttk.Label(files_frame, text="Исходная книга (.epub)").grid(
            row=0, column=0, sticky="w"
        )
        ttk.Entry(files_frame, textvariable=self.input_path).grid(
            row=1, column=0, sticky="ew", pady=(4, 10), padx=(0, 8)
        )
        ttk.Button(files_frame, text="Выбрать файл…", command=self._choose_input).grid(
            row=1, column=1, sticky="ew", pady=(4, 10)
        )

        ttk.Label(files_frame, text="Папка для готовой книги").grid(
            row=2, column=0, sticky="w"
        )
        ttk.Entry(files_frame, textvariable=self.output_dir).grid(
            row=3, column=0, sticky="ew", pady=(4, 0), padx=(0, 8)
        )
        ttk.Button(
            files_frame, text="Выбрать папку…", command=self._choose_output
        ).grid(row=3, column=1, sticky="ew", pady=(4, 0))

        stages_frame = ttk.LabelFrame(
            outer, text="Этапы обработки", padding=12, style="Section.TLabelframe"
        )
        stages_frame.pack(fill="x", pady=(0, 12))

        descriptions = [
            "Находит ссылки на примечания и преобразует их в EPUB-сноски.",
            "Объединяет сноски, которые хранятся в отдельных XHTML-файлах.",
            "Преобразует сноски в формат всплывающих окон Kindle.",
        ]

        for index, (_, title, _) in enumerate(STAGES):
            row = ttk.Frame(stages_frame)
            row.pack(fill="x", pady=3)
            ttk.Checkbutton(
                row, text=title, variable=self.stage_vars[index]
            ).pack(anchor="w")
            ttk.Label(
                stages_frame,
                text=descriptions[index],
                foreground="#666666",
                wraplength=680,
            ).pack(anchor="w", padx=(25, 0), pady=(0, 4))

        actions = ttk.Frame(outer)
        actions.pack(fill="x", pady=(0, 12))

        ttk.Button(
            actions,
            text="Обработать всю книгу",
            style="Main.TButton",
            command=self._run_all,
        ).pack(side="left", fill="x", expand=True, padx=(0, 6))

        ttk.Button(
            actions,
            text="Запустить выбранные",
            style="Main.TButton",
            command=self._run_selected,
        ).pack(side="left", fill="x", expand=True, padx=(6, 0))

        individual = ttk.Frame(outer)
        individual.pack(fill="x", pady=(0, 12))
        for index, (_, title, _) in enumerate(STAGES):
            ttk.Button(
                individual,
                text=f"Только этап {index + 1}",
                command=lambda i=index: self._run_one(i),
            ).pack(side="left", expand=True, fill="x", padx=(0 if index == 0 else 4, 0))

        progress_frame = ttk.Frame(outer)
        progress_frame.pack(fill="x", pady=(0, 8))
        self.status_label = ttk.Label(progress_frame, text="Готово к работе")
        self.status_label.pack(side="left")
        self.progress = ttk.Progressbar(progress_frame, mode="indeterminate", length=180)
        self.progress.pack(side="right")

        log_frame = ttk.LabelFrame(
            outer, text="Журнал обработки", padding=8, style="Section.TLabelframe"
        )
        log_frame.pack(fill="both", expand=True)

        log_container = ttk.Frame(log_frame)
        log_container.pack(fill="both", expand=True)
        self.log = tk.Text(
            log_container,
            height=12,
            wrap="word",
            state="disabled",
            font=("Consolas", 9),
            background="#fafafa",
        )
        scrollbar = ttk.Scrollbar(log_container, orient="vertical", command=self.log.yview)
        self.log.configure(yscrollcommand=scrollbar.set)
        self.log.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        bottom = ttk.Frame(outer)
        bottom.pack(fill="x", pady=(8, 0))
        ttk.Button(bottom, text="Очистить журнал", command=self._clear_log).pack(
            side="left"
        )
        ttk.Button(bottom, text="Открыть папку результата", command=self._open_output).pack(
            side="right"
        )

    def _choose_input(self) -> None:
        path = filedialog.askopenfilename(
            title="Выберите EPUB-книгу",
            filetypes=[("EPUB-книги", "*.epub"), ("Все файлы", "*.*")],
        )
        if path:
            self.input_path.set(path)
            if not self.output_dir.get():
                self.output_dir.set(str(Path(path).parent))

    def _choose_output(self) -> None:
        path = filedialog.askdirectory(title="Выберите папку для результата")
        if path:
            self.output_dir.set(path)

    def _append_log(self, text: str) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", text.rstrip() + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def _clear_log(self) -> None:
        if self.is_running:
            return
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")

    def _open_output(self) -> None:
        folder = self.output_dir.get().strip()
        if not folder or not Path(folder).is_dir():
            messagebox.showinfo("Папка не выбрана", "Сначала выберите папку для результата.")
            return
        try:
            if sys.platform == "win32":
                import os
                os.startfile(folder)
            elif sys.platform == "darwin":
                subprocess.Popen(["open", folder])
            else:
                subprocess.Popen(["xdg-open", folder])
        except Exception as exc:
            messagebox.showerror("Не удалось открыть папку", str(exc))

    def _run_all(self) -> None:
        self._start_processing([0, 1, 2], "Полная обработка")

    def _run_selected(self) -> None:
        selected = [i for i, var in enumerate(self.stage_vars) if var.get()]
        if not selected:
            messagebox.showwarning("Нет выбранных этапов", "Отметьте хотя бы один этап.")
            return
        self._start_processing(selected, "Выбранные этапы")

    def _run_one(self, index: int) -> None:
        self._start_processing([index], f"Только этап {index + 1}")

    def _start_processing(self, stage_indices: list[int], mode: str) -> None:
        if self.is_running:
            return

        source_text = self.input_path.get().strip().strip('"')
        output_text = self.output_dir.get().strip().strip('"')

        if not source_text:
            messagebox.showwarning("Не выбран файл", "Выберите исходную EPUB-книгу.")
            return

        source = Path(source_text).expanduser()
        if not source.is_file():
            messagebox.showerror("Файл не найден", f"Не удалось найти файл:\n{source}")
            return
        if source.suffix.lower() != ".epub":
            messagebox.showerror("Неверный формат", "Исходный файл должен иметь расширение .epub.")
            return

        if not output_text:
            messagebox.showwarning("Не выбрана папка", "Выберите папку для готовой книги.")
            return

        output = Path(output_text).expanduser()
        try:
            output.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            messagebox.showerror("Ошибка папки", str(exc))
            return

        missing = [
            STAGES[i][0] for i in stage_indices if not (APP_DIR / STAGES[i][0]).is_file()
        ]
        if missing:
            messagebox.showerror(
                "Не найдены скрипты",
                "Положите app.py рядом со всеми скриптами проекта.\n\n"
                + "\n".join(missing),
            )
            return

        self.is_running = True
        self._set_controls_enabled(False)
        self.progress.start(10)
        self.status_label.configure(text="Идёт обработка…")
        self._append_log("")
        self._append_log(f"=== {mode} ===")
        self._append_log(f"Входной файл: {source}")
        self._append_log(f"Папка результата: {output}")
        self._append_log("Оригинальный файл не изменяется.")

        thread = threading.Thread(
            target=self._worker,
            args=(source, output, stage_indices),
            daemon=True,
        )
        thread.start()

    def _worker(self, source: Path, output_dir: Path, stage_indices: list[int]) -> None:
        try:
            with tempfile.TemporaryDirectory(prefix="epubGoodNotes_") as temp_name:
                work_dir = Path(temp_name)
                current = work_dir / source.name
                shutil.copy2(source, current)

                for index in stage_indices:
                    script_name, title, suffix = STAGES[index]
                    script_path = APP_DIR / script_name
                    self.messages.put(("status", title))
                    self.messages.put(("log", f"\n--- {title} ---"))

                    if index == 0:
                        # epub_notes.py принимает только входной файл и сам создаёт *_popup.epub.
                        expected = current.with_name(current.stem + "_popup.epub")
                        command = [sys.executable, str(script_path), str(current)]
                    else:
                        expected = work_dir / f"{source.stem}{suffix}.epub"
                        command = [sys.executable, str(script_path), str(current), str(expected)]

                    # На Windows дочерний Python может выбрать системную кодировку
                    # (например, cp1252), в которой русские сообщения не печатаются.
                    # Принудительно включаем UTF-8 для stdout/stderr дочерних скриптов.
                    import os
                    child_env = os.environ.copy()
                    child_env["PYTHONIOENCODING"] = "utf-8"
                    child_env["PYTHONUTF8"] = "1"

                    result = subprocess.run(
                        command,
                        cwd=APP_DIR,
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        env=child_env,
                    )

                    if result.stdout.strip():
                        self.messages.put(("log", result.stdout.strip()))
                    if result.stderr.strip():
                        self.messages.put(("log", result.stderr.strip()))

                    # merge_note_files.py возвращает код 1, если объединять нечего.
                    # Это штатная ситуация: продолжаем цепочку с исходным EPUB этого этапа.
                    if (
                        index == 1
                        and result.returncode == 1
                        and "ничего не делаю" in result.stdout.lower()
                    ):
                        shutil.copy2(current, expected)
                        self.messages.put((
                            "log",
                            "Отдельных файлов сносок нет — этап пропущен, обработка продолжается."
                        ))
                    elif result.returncode != 0:
                        details = result.stderr.strip() or result.stdout.strip()
                        if not details:
                            details = "Скрипт не вывел подробностей."
                        raise RuntimeError(
                            f"Этап {index + 1} ({script_name}) завершился "
                            f"с кодом {result.returncode}.\\n\\n{details}"
                        )

                    if not expected.is_file():
                        raise RuntimeError(
                            f"Скрипт завершился без ошибки, но выходной файл не найден:\n{expected}"
                        )

                    current = expected
                    self.messages.put(("log", f"Этап {index + 1} завершён."))

                final_path = output_dir / current.name
                if final_path.resolve() == source.resolve():
                    raise RuntimeError("Путь результата совпадает с исходным файлом.")

                shutil.copy2(current, final_path)
                self.messages.put(("done", str(final_path)))

        except Exception as exc:
            self.messages.put(("error", str(exc)))

    def _set_controls_enabled(self, enabled: bool) -> None:
        state = "normal" if enabled else "disabled"
        for child in self.root.winfo_children():
            self._set_widget_state(child, state)

    def _set_widget_state(self, widget: tk.Widget, state: str) -> None:
        try:
            if isinstance(widget, (ttk.Button, ttk.Checkbutton)):
                widget.configure(state=state)
        except tk.TclError:
            pass
        for child in widget.winfo_children():
            self._set_widget_state(child, state)

    def _process_messages(self) -> None:
        try:
            while True:
                kind, value = self.messages.get_nowait()
                if kind == "log":
                    self._append_log(value)
                elif kind == "status":
                    self.status_label.configure(text=value)
                elif kind == "done":
                    self._append_log(f"\nГОТОВО! Файл сохранён:\n{value}")
                    self._finish()
                    messagebox.showinfo("Обработка завершена", f"Готовая книга сохранена:\n{value}")
                elif kind == "error":
                    self._append_log(f"\nОШИБКА:\n{value}")
                    self._finish()
                    messagebox.showerror("Ошибка обработки", value)
        except queue.Empty:
            pass
        self.root.after(100, self._process_messages)

    def _finish(self) -> None:
        self.is_running = False
        self.progress.stop()
        self.status_label.configure(text="Готово")
        self._set_controls_enabled(True)


def main() -> None:
    root = tk.Tk()
    EpubGoodNotesApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
