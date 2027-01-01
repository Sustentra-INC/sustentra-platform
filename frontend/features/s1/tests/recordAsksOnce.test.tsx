/* @vitest-environment jsdom */
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { Box } from "../document-panel/RecordCard";
import type { DocumentRecordState } from "../document-panel/useDocumentRecord";

/** Flag 272: one click on a record's box asks for its place once. */

const state = { missing: new Set(), invalid: new Map() } as unknown as DocumentRecordState;

afterEach(cleanup);

describe("a record box", () => {
  const draw = () => {
    const ask = vi.fn();
    render(<Box id="quantity.number" label="Fuel quantity" value="9" state={state} readOnly={false} onChange={() => undefined} onFocus={ask} />);
    return { ask, box: screen.getByRole("textbox") };
  };

  it("asks once when a click also gives it the cursor", () => {
    const { ask, box } = draw();
    fireEvent.mouseDown(box);
    fireEvent.focus(box);
    fireEvent.click(box);
    expect(ask).toHaveBeenCalledTimes(1);
  });

  it("asks again at each later click", () => {
    const { ask, box } = draw();
    fireEvent.focus(box);
    for (const clicks of [2, 3]) {
      fireEvent.mouseDown(box);
      fireEvent.click(box);
      expect(ask).toHaveBeenCalledTimes(clicks);
    }
  });

});
