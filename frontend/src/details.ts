// Подробности книги: открываются кликом по карточке.

import { bytesLabel } from "./catalog_state";
import type { CatalogState } from "./catalog_state";
import type { Cards } from "./cards";
import { make, svgIcon, type Elements } from "./dom";
import { renderTagChips } from "./tag_chips";
import type { ApiClient } from "./api";
import type { BookDto, BookInfoDto } from "./types";

export interface DetailsDeps {
  doc: Document;
  el: Elements;
  state: CatalogState;
  api: Pick<ApiClient, "get">;
  cards: Pick<Cards, "coverNode">;
  openBook(book: BookDto): void;
  editBook(book: BookDto): void;
  applyTagFilter(name: string): void;
  fillFiles(container: HTMLElement, book: BookDto): Promise<void>;
  fillEditions(book: BookDto): Promise<void>;
}

export interface DetailsDialog {
  openDetails(book: BookDto): void;
}

/** «ru» → «русский». Незнакомый код Intl возвращает как есть. */
function languageName(code: string): string {
  return new Intl.DisplayNames("ru", { type: "language" }).of(code) ?? code;
}

export function createDetails(deps: DetailsDeps): DetailsDialog {
  const { doc, el, state } = deps;

  /** Строки карточки в порядке показа. Пустые поля не выводятся. */
  function rows(book: BookDto, info: Partial<BookInfoDto>): Array<[string, string]> {
    const year = book.year ?? info.year;
    const all: Array<[string, string | null | undefined]> = [
      ["Год издания", year ? String(year) : null],
      ["Автор", book.author || info.author],
      ["Жанр", info.genre],
      ["Издательство", info.publisher],
      ["Язык", info.language ? languageName(info.language) : null],
      ["ISBN", info.isbn],
      ["Формат", book.formats.map((format) => format.toUpperCase()).join(", ")],
      ["Качество", info.has_text == null ? null : info.has_text ? "Текст" : "Скан без текста"],
      ["Раздел", book.section],
      ["Размер", bytesLabel(book.size_mb)],
      ["Правки", book.edited ? "есть ручные правки" : null],
      ["Путь", book.key],
    ];
    return all.filter((row): row is [string, string] => Boolean(row[1]));
  }

  function renderProps(book: BookDto, info: Partial<BookInfoDto>): void {
    el.dProps.replaceChildren(
      ...rows(book, info).map(([name, value]) => {
        const row = make(doc, "div");
        row.append(make(doc, "dt", "", name), make(doc, "dd", "", value));
        return row;
      }),
    );
    if (book.tags.length) {
      const tagsBox = make(doc, "dd", "tags");
      renderTagChips(doc, tagsBox, book.tags, {
        onClick: (tag) => {
          el.details.close();
          deps.applyTagFilter(tag.name);
        },
      });
      const row = make(doc, "div");
      row.append(make(doc, "dt", "", "Теги"), tagsBox);
      el.dProps.append(row);
    }
  }

  function renderDescription(text: string | null | undefined): void {
    const paragraphs = text ? text.split("\n") : [];
    el.dDescription.replaceChildren(...paragraphs.map((line) => make(doc, "p", "", line)));
  }

  // Ответ на предыдущую книгу не должен попасть в карточку следующей.
  let latest = 0;

  async function loadInfo(book: BookDto): Promise<void> {
    const ticket = ++latest;
    try {
      const info = await deps.api.get<BookInfoDto>(`/api/info?key=${encodeURIComponent(book.key)}`);
      if (ticket !== latest) return;
      renderProps(book, info);
      renderDescription(info.description);
    } catch (error) {
      if (ticket !== latest) return;
      el.dDescription.replaceChildren(
        make(doc, "p", "f-meta", `сведения не загрузились: ${(error as Error).message}`),
      );
    }
  }

  function openDetails(book: BookDto): void {
    el.dCover.replaceChildren(deps.cards.coverNode(book));
    el.dTitle.textContent = book.title;
    renderProps(book, {});
    renderDescription(null);

    const actions: HTMLButtonElement[] = [];
    if (state.hostDesktop) {
      const open = make(doc, "button", "btn primary", "Открыть в папке");
      open.type = "button";
      open.prepend(svgIcon(doc, "folder"));
      open.onclick = () => deps.openBook(book);
      actions.push(open);
    }
    if (state.local) {
      const edit = make(doc, "button", "btn", "Править");
      edit.type = "button";
      edit.prepend(svgIcon(doc, "edit"));
      edit.onclick = () => deps.editBook(book);
      actions.push(edit);
    }
    el.dActions.replaceChildren(...actions);
    el.dActions.hidden = !actions.length;

    // Переход к другому изданию идёт в уже открытом диалоге.
    if (!el.details.open) {
      el.details.showModal();
      el.dClose.focus();
    }
    el.details.scrollTop = 0;
    void deps.fillFiles(el.dFiles, book);
    void deps.fillEditions(book);
    void loadInfo(book);
  }

  return { openDetails };
}
