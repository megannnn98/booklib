// Лист файлов карточки: удалённый клиент нажимает на карточку и получает
// ссылки на скачивание каждого формата. Ручки /api/files и /api/download
// публичные, поэтому ссылку можно открыть и без собственной страницы.
// Своему клиенту рядом с файлом видна кнопка торрента: его создаёт qBittorrent.

import type { ApiClient } from "./api";
import { bytesLabel, type CatalogState } from "./catalog_state";
import { make, svgIcon, type Elements } from "./dom";
import type { BookDto, FileEntryDto } from "./types";

export interface FilesDeps {
  doc: Document;
  el: Elements;
  state: Pick<CatalogState, "local">;
  api: ApiClient;
}

export interface FilesDialog {
  openFiles(book: BookDto): Promise<void>;
  fillFiles(container: HTMLElement, book: BookDto): Promise<void>;
  fileLinkNode(book: BookDto, item: FileEntryDto): HTMLAnchorElement;
}

export function createFiles(deps: FilesDeps): FilesDialog {
  const { doc, el } = deps;

  function fileLinkNode(book: BookDto, item: FileEntryDto): HTMLAnchorElement {
    const link = doc.createElement("a");
    link.className = "file-link";
    link.href =
      `/api/download?key=${encodeURIComponent(book.key)}` +
      `&file=${encodeURIComponent(item.file)}`;
    link.download = item.name;
    link.append(
      make(doc, "span", "fmt", item.format),
      make(doc, "span", "f-name", item.name),
      make(doc, "span", "f-meta", bytesLabel(item.size_mb ?? 0)),
      svgIcon(doc, "download"),
    );
    return link;
  }

  function saveBlob(blob: Blob, name: string): void {
    const link = doc.createElement("a");
    link.href = URL.createObjectURL(blob);
    link.download = name;
    link.click();
    // Не сразу: браузер начинает читать blob уже после клика.
    setTimeout(() => URL.revokeObjectURL(link.href), 60_000);
  }

  /** Итог пишется рядом с кнопкой: тост оказался бы под модальной карточкой. */
  function torrentNodes(book: BookDto, item: FileEntryDto): [HTMLButtonElement, HTMLElement] {
    const result = make(doc, "div", "torrent-result");
    result.setAttribute("role", "status");
    const button = make(doc, "button", "btn", "Создать торрент");
    button.type = "button";
    button.onclick = async () => {
      button.disabled = true;
      button.textContent = "Создаю…";
      result.textContent = "";
      result.classList.remove("error");
      try {
        const torrent = await deps.api.file("/api/torrent", { key: book.key, file: item.file });
        saveBlob(torrent, `${item.name}.torrent`);
        result.textContent = "Торрент скачан";
      } catch (error) {
        result.textContent = `Не удалось создать торрент: ${(error as Error).message}`;
        result.classList.add("error");
      } finally {
        button.disabled = false;
        button.textContent = "Создать торрент";
      }
    };
    return [button, result];
  }

  function fileRow(book: BookDto, item: FileEntryDto): HTMLElement {
    const row = make(doc, "div", "file-row");
    row.append(fileLinkNode(book, item));
    if (deps.state.local) {
      row.append(...torrentNodes(book, item));
    }
    return row;
  }

  async function fillFiles(container: HTMLElement, book: BookDto): Promise<void> {
    container.replaceChildren(make(doc, "div", "f-meta", "загружаю…"));
    try {
      const items = await deps.api.get<FileEntryDto[]>(
        `/api/files?key=${encodeURIComponent(book.key)}`,
      );
      container.replaceChildren(
        ...(items.length
          ? items.map((item) => fileRow(book, item))
          : [make(doc, "div", "f-meta", "файлов нет")]),
      );
    } catch (error) {
      container.replaceChildren(
        make(doc, "div", "f-meta", `не удалось загрузить: ${(error as Error).message}`),
      );
    }
  }

  function openFiles(book: BookDto): Promise<void> {
    el.filesTitle.textContent = book.title || book.key;
    el.files.showModal();
    return fillFiles(el.filesList, book);
  }

  return { openFiles, fillFiles, fileLinkNode };
}
