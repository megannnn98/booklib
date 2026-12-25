// Издания одной книги в карточке подробностей: переход между ними, а для
// владельца — «Объединить с…» и «Отделить». Файлы при этом не меняются.

import type { ApiClient } from "./api";
import { bytesLabel } from "./catalog_state";
import { make, type Elements } from "./dom";
import type { CatalogState } from "./catalog_state";
import type { Toast } from "./toast";
import type { BookDto, BooksResponse } from "./types";

const SEARCH_LIMIT = 8;
const SEARCH_DELAY_MS = 250;

export interface EditionsDeps {
  doc: Document;
  el: Elements;
  state: CatalogState;
  api: ApiClient;
  toast: Toast;
  openDetails(book: BookDto): void;
  loadStatus(): Promise<void>;
  loadSections(): Promise<void>;
  loadFormats(): Promise<void>;
  loadBooks(): Promise<void>;
}

export interface Editions {
  fillEditions(book: BookDto): Promise<void>;
}

export function createEditions(deps: EditionsDeps): Editions {
  const { doc, el, state, api } = deps;

  function bookButton(book: BookDto, onClick: () => void): HTMLButtonElement {
    const button = make(doc, "button", "edition");
    button.type = "button";
    const facts = [book.author, book.year, book.formats.join(", ").toUpperCase(), bytesLabel(book.size_mb)];
    button.append(
      make(doc, "span", "f-name", book.title),
      make(doc, "span", "f-meta", facts.filter(Boolean).join(" · ")),
    );
    button.onclick = onClick;
    return button;
  }

  async function change(action: "join" | "split", payload: object, book: BookDto): Promise<void> {
    try {
      await api.send(`/api/editions/${action}`, "POST", payload);
    } catch (error) {
      deps.toast.show(`Не получилось: ${(error as Error).message}`, true);
      return;
    }
    deps.toast.show(action === "join" ? "Книги объединены" : "Издание отделено");
    // Пока шёл запрос, могли открыть другую книгу: её не перебиваем.
    if (el.details.open && shown === book.key) {
      void fillEditions(book);
    }
    await Promise.all([deps.loadStatus(), deps.loadSections(), deps.loadFormats(), deps.loadBooks()]);
  }

  function joinNode(book: BookDto, members: readonly BookDto[]): HTMLElement {
    const box = make(doc, "div", "edition-join");
    const open = make(doc, "button", "btn", "Объединить с…");
    open.type = "button";
    const input = make(doc, "input");
    input.type = "search";
    input.placeholder = "название или автор другой книги";
    input.setAttribute("aria-label", "Найти книгу для объединения");
    input.hidden = true;
    const results = make(doc, "div", "edition-list");
    const own = new Set(members.map((item) => item.key));

    let timer: ReturnType<typeof setTimeout> | undefined;
    let latest = 0;
    async function search(): Promise<void> {
      const ticket = ++latest;
      const query = input.value.trim();
      if (!query) {
        results.replaceChildren();
        return;
      }
      try {
        const params = new URLSearchParams({ q: query, limit: String(SEARCH_LIMIT) });
        const data = await api.get<BooksResponse>(`/api/books?${params}`);
        if (ticket !== latest) return;
        const found = data.books.filter((item) => !own.has(item.key));
        results.replaceChildren(
          ...(found.length
            ? found.map((item) =>
                bookButton(item, () => void change("join", { key: book.key, other: item.key }, book)))
            : [make(doc, "div", "f-meta", "ничего не найдено")]),
        );
      } catch (error) {
        if (ticket !== latest) return;
        results.replaceChildren(make(doc, "div", "f-meta", `поиск не удался: ${(error as Error).message}`));
      }
    }
    input.oninput = () => {
      clearTimeout(timer);
      timer = setTimeout(() => void search(), SEARCH_DELAY_MS);
    };
    open.onclick = () => {
      open.hidden = true;
      input.hidden = false;
      input.focus();
    };
    box.append(open, input, results);
    return box;
  }

  // Ответ на предыдущую книгу не должен попасть в карточку следующей.
  let shown = "";
  let latestFill = 0;

  async function fillEditions(book: BookDto): Promise<void> {
    const ticket = ++latestFill;
    shown = book.key;
    el.dEditions.replaceChildren();
    let members: BookDto[];
    try {
      members = await api.get<BookDto[]>(`/api/editions?key=${encodeURIComponent(book.key)}`);
    } catch (error) {
      if (ticket === latestFill) {
        el.dEditions.replaceChildren(
          make(doc, "div", "f-meta", `издания не загрузились: ${(error as Error).message}`),
        );
      }
      return;
    }
    if (ticket !== latestFill) return;

    const nodes: HTMLElement[] = [];
    if (members.length > 1) {
      const list = make(doc, "div", "edition-list");
      for (const item of members) {
        const button = bookButton(item, () => deps.openDetails(item));
        if (item.key === book.key) {
          button.setAttribute("aria-current", "true");
        }
        list.append(button);
      }
      nodes.push(make(doc, "h3", "", `Издания: ${members.length}`), list);
      if (state.local) {
        const split = make(doc, "button", "btn", "Отделить это издание");
        split.type = "button";
        split.onclick = () => void change("split", { key: book.key }, book);
        nodes.push(split);
      }
    }
    if (state.local) {
      nodes.push(joinNode(book, members));
    }
    el.dEditions.replaceChildren(...nodes);
  }

  return { fillEditions };
}
