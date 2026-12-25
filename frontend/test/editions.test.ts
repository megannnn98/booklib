import { describe, expect, it, vi } from "vitest";

import { createState } from "../src/catalog_state";
import { findElements } from "../src/dom";
import { createEditions } from "../src/editions";
import { stubBackend, type BackendRoute } from "./helpers/backend";
import { makeBook } from "./helpers/books";
import { mountPage } from "./helpers/page";

const OLD = makeBook({ key: "old", year: 1948, editions: 2 });
const NEW = makeBook({ key: "new", year: 2003, editions: 2 });

function setup(local: boolean, routes: Record<string, BackendRoute>) {
  const doc = mountPage();
  const el = findElements(doc);
  const backend = stubBackend(routes);
  const deps = {
    doc,
    el,
    state: createState(null, { local }),
    api: backend.api,
    toast: { show: vi.fn() },
    openDetails: vi.fn(),
    loadStatus: vi.fn(async () => {}),
    loadSections: vi.fn(async () => {}),
    loadFormats: vi.fn(async () => {}),
    loadBooks: vi.fn(async () => {}),
  };
  const button = (text: string) =>
    [...el.dEditions.querySelectorAll("button")].find((node) => node.textContent?.includes(text));
  return { el, backend, deps, button, editions: createEditions(deps) };
}

describe("editions in the details dialog", () => {
  it("lists editions, marks the open one and moves to another", async () => {
    const { el, deps, editions } = setup(false, { "/api/editions": [NEW, OLD] });
    await editions.fillEditions(NEW);
    const items = [...el.dEditions.querySelectorAll<HTMLButtonElement>(".edition")];
    expect(items.map((node) => node.getAttribute("aria-current"))).toEqual(["true", null]);
    items[1]?.click();
    expect(deps.openDetails).toHaveBeenCalledWith(OLD);
  });

  it("offers no changes to a guest", async () => {
    const { button, editions } = setup(false, { "/api/editions": [NEW, OLD] });
    await editions.fillEditions(NEW);
    expect(button("Отделить")).toBeUndefined();
    expect(button("Объединить")).toBeUndefined();
  });

  it("does not offer to split a book with one edition", async () => {
    const { button, editions } = setup(true, { "/api/editions": [NEW] });
    await editions.fillEditions(NEW);
    expect(button("Отделить")).toBeUndefined();
    expect(button("Объединить")).toBeDefined();
  });

  it("splits the open edition and reloads the catalogue", async () => {
    const { backend, button, deps, editions } = setup(true, {
      "/api/editions": [NEW, OLD],
      "/api/editions/split": { ok: true },
    });
    await editions.fillEditions(NEW);
    button("Отделить")?.click();
    await vi.waitFor(() => expect(deps.loadBooks).toHaveBeenCalled());
    const call = backend.find("POST", "/api/editions/split");
    expect(call?.body).toEqual({ key: "new" });
    expect(call?.headers["X-Booklib"]).toBe("1");
  });

  it("joins with a found book, hiding editions it already has", async () => {
    const other = makeBook({ key: "other", title: "Анализ, часть 2" });
    const { el, backend, button, deps, editions } = setup(true, {
      "/api/editions": [NEW, OLD],
      "/api/editions/join": { ok: true },
      "/api/books": { total: 2, books: [OLD, other] },
    });
    await editions.fillEditions(NEW);
    button("Объединить")?.click();
    const input = el.dEditions.querySelector("input")!;
    input.value = "анализ";
    input.dispatchEvent(new Event("input"));
    await vi.waitFor(() => expect(button("часть 2")).toBeDefined());
    expect(el.dEditions.querySelectorAll(".edition-join .edition")).toHaveLength(1);
    button("часть 2")?.click();
    await vi.waitFor(() => expect(deps.loadBooks).toHaveBeenCalled());
    expect(backend.find("POST", "/api/editions/join")?.body).toEqual({ key: "new", other: "other" });
  });

  it("reports a refused change and leaves the catalogue alone", async () => {
    const { button, deps, editions } = setup(true, {
      "/api/editions": [NEW, OLD],
      "/api/editions/split": () => {
        throw new Error("у карточки нет других изданий");
      },
    });
    await editions.fillEditions(NEW);
    button("Отделить")?.click();
    await vi.waitFor(() =>
      expect(deps.toast.show).toHaveBeenCalledWith("Не получилось: у карточки нет других изданий", true));
    expect(deps.loadBooks).not.toHaveBeenCalled();
  });

  it("ignores a late answer for the previous book", async () => {
    let release: (value: unknown) => void = () => {};
    const slow = new Promise((resolve) => { release = resolve; });
    const { el, editions } = setup(false, {
      "/api/editions": (call: { path: string }) => (call.path.endsWith("=old") ? slow : [NEW]),
    });
    const first = editions.fillEditions(OLD);
    await editions.fillEditions(NEW);
    release([OLD, NEW]);
    await first;
    expect(el.dEditions.querySelectorAll(".edition")).toHaveLength(0);
  });
});
