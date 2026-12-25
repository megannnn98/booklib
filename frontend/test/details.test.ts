import { describe, expect, it, vi } from "vitest";

import { createCards } from "../src/cards";
import { createState } from "../src/catalog_state";
import { findElements } from "../src/dom";
import { createDetails } from "../src/details";
import type { BookInfoDto } from "../src/types";
import { makeBook, makeBookTag } from "./helpers/books";
import { mountPage } from "./helpers/page";

const EMPTY_INFO: BookInfoDto = {
  author: null, year: null, publisher: null, language: null,
  genre: null, isbn: null, description: null, has_text: null,
};

const flush = () => new Promise((resolve) => setTimeout(resolve, 0));

function setup(stateOverrides: Parameters<typeof createState>[1] = {}) {
  const doc = mountPage();
  const el = findElements(doc);
  const state = createState(null, stateOverrides);
  const cards = createCards({
    doc,
    state,
    openDetails: vi.fn(),
    editBook: vi.fn(),
    openBook: vi.fn(),
    openFiles: vi.fn(),
    applyTagFilter: vi.fn(),
    sortBy: vi.fn(),
  });
  const getInfo = vi.fn(async (_path: string): Promise<BookInfoDto> => EMPTY_INFO);
  const deps = {
    doc,
    el,
    state,
    api: { get: <T>(path: string) => getInfo(path) as Promise<T> },
    cards,
    openBook: vi.fn(),
    editBook: vi.fn(),
    applyTagFilter: vi.fn(),
    fillFiles: vi.fn(async () => {}),
    fillEditions: vi.fn(async () => {}),
  };
  return { doc, el, state, deps, getInfo, details: createDetails(deps) };
}

describe("details dialog", () => {
  it("fills the cover, title and properties", () => {
    const { el, details } = setup();
    details.openDetails(
      makeBook({
        title: "Анализ",
        author: "Фихтенгольц",
        year: 1948,
        section: "Математика",
        formats: ["pdf", "djvu"],
        size_mb: 12.5,
        key: "math/Анализ",
      }),
    );

    expect(el.details.open).toBe(true);
    expect(el.dCover.querySelector("img")).not.toBeNull();
    expect(el.dTitle.textContent).toBe("Анализ");

    const props = [...el.dProps.querySelectorAll("dt, dd")].map((node) => node.textContent);
    expect(props).toEqual([
      "Год издания",
      "1948",
      "Автор",
      "Фихтенгольц",
      "Формат",
      "PDF, DJVU",
      "Раздел",
      "Математика",
      "Размер",
      "12.5 МБ",
      "Путь",
      "math/Анализ",
    ]);
  });

  it("leaves out empty fields", () => {
    const { el, details } = setup();
    details.openDetails(makeBook({ author: null, year: null, section: null }));
    const names = [...el.dProps.querySelectorAll("dt")].map((node) => node.textContent);
    expect(names).toEqual(["Формат", "Размер", "Путь"]);
  });

  it("adds what the files say, keeping the catalogue author", async () => {
    const { el, getInfo, details } = setup();
    getInfo.mockResolvedValue({
      author: "Из файла", year: 2001, publisher: "Наука", language: "ru",
      genre: "Философия", isbn: "9780306406157", description: "Первый.\nВторой.", has_text: 0,
    });
    details.openDetails(makeBook({ key: "a/б", author: "Из каталога", year: null, section: null }));
    await flush();

    expect(getInfo).toHaveBeenCalledWith(`/api/info?key=${encodeURIComponent("a/б")}`);
    const props = [...el.dProps.querySelectorAll("dt, dd")].map((node) => node.textContent);
    expect(props.slice(0, 16)).toEqual([
      "Год издания", "2001", "Автор", "Из каталога", "Жанр", "Философия",
      "Издательство", "Наука", "Язык", "русский", "ISBN", "9780306406157",
      "Формат", "PDF", "Качество", "Скан без текста",
    ]);
    const paragraphs = [...el.dDescription.querySelectorAll("p")].map((node) => node.textContent);
    expect(paragraphs).toEqual(["Первый.", "Второй."]);
  });

  it("ignores a late answer for the previously opened book", async () => {
    const { el, getInfo, details } = setup();
    let answerFirst: (info: BookInfoDto) => void = () => {};
    getInfo.mockReturnValueOnce(new Promise((resolve) => { answerFirst = resolve; }));
    details.openDetails(makeBook({ key: "first" }));
    details.openDetails(makeBook({ key: "second" }));
    await flush();
    answerFirst({ ...EMPTY_INFO, description: "чужое описание" });
    await flush();
    expect(el.dDescription.textContent).toBe("");
    expect(el.dProps.textContent).toContain("second");
  });

  it("keeps the basic card when the details request fails", async () => {
    const { el, getInfo, details } = setup();
    getInfo.mockRejectedValue(new Error("HTTP 500"));
    details.openDetails(makeBook());
    await flush();
    expect(el.dDescription.textContent).toBe("сведения не загрузились: HTTP 500");
    expect(el.dProps.textContent).toContain("math/Анализ");
  });

  it("adds the manual-edit row for an edited card", () => {
    const { el, details } = setup();
    details.openDetails(makeBook({ edited: true }));
    const props = [...el.dProps.querySelectorAll("dt, dd")].map((node) => node.textContent);
    expect(props.slice(-4, -2)).toEqual(["Правки", "есть ручные правки"]);
  });

  it("renders tags and filters by one, closing the drawer", () => {
    const { el, deps, details } = setup();
    details.openDetails(
      makeBook({ tags: [makeBookTag({ name: "Платон" }), makeBookTag({ id: 2, name: "Гегель" })] }),
    );

    const tags = [...el.dProps.querySelectorAll(".tags .tag-chip")];
    expect(tags.map((tag) => tag.textContent)).toEqual(["Платон", "Гегель"]);

    tags[1]?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    expect(el.details.open).toBe(false);
    expect(deps.applyTagFilter).toHaveBeenCalledWith("Гегель");
  });

  it("offers both host actions to a local host desktop client", () => {
    const { el, deps, details } = setup({ local: true, hostDesktop: true });
    details.openDetails(makeBook());

    const labels = [...el.dActions.querySelectorAll("button")].map((button) => button.textContent);
    expect(labels).toEqual(["Открыть в папке", "Править"]);
    expect(el.dActions.hidden).toBe(false);

    el.dActions.querySelectorAll("button")[0]?.click();
    expect(deps.openBook).toHaveBeenCalledTimes(1);

    el.dActions.querySelectorAll("button")[1]?.click();
    expect(deps.editBook).toHaveBeenCalledTimes(1);
  });

  it("keeps only the edit action for a trusted LAN admin", () => {
    const { el, details } = setup({ local: true, hostDesktop: false });
    details.openDetails(makeBook());
    const labels = [...el.dActions.querySelectorAll("button")].map((button) => button.textContent);
    expect(labels).toEqual(["Править"]);
  });

  it("hides the action row for a guest", () => {
    const { el, details } = setup({ local: false, hostDesktop: false });
    details.openDetails(makeBook());
    expect(el.dActions.querySelectorAll("button")).toHaveLength(0);
    expect(el.dActions.hidden).toBe(true);
  });

  it("loads the file list into the drawer", () => {
    const { el, deps, details } = setup();
    const book = makeBook();
    details.openDetails(book);
    expect(deps.fillFiles).toHaveBeenCalledWith(el.dFiles, book);
  });

  it("focuses the close button so Escape and Tab work from the drawer", () => {
    const { el, details } = setup();
    details.openDetails(makeBook());
    expect(document.activeElement).toBe(el.dClose);
  });
});
