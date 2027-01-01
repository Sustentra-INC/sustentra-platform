"use client";

import { useId, useState, type ReactNode } from "react";

import { AUDIT_WORDS, MARK_RULES, REQUEST_ENDINGS, STATUS_THINGS, TONES, WHO_WORDS, type Word } from "../constants/statusWords";
import { IconSearch } from "./icons";
import { StatusMark, WhoMark } from "./StatusMark";

/** Lower case with one kind of apostrophe, hyphen and space, so "client's" finds "client’s" and pasted text matches. */
const plain = (text: string): string =>
  text.toLowerCase().replace(/[‘’]/g, "'").replace(/[\u2010\u2011]/g, "-").replace(/\s+/g, " ").trim();

/** The Glossary of the design sheet: the one reference for the words, colours and marks. Read only.
 *  `standard` is the open engagement's Assurance standard, which the "Prints as" wording follows. */
export function ReferenceGlossaryPage({ standard }: { standard: string }) {
  const [query, setQuery] = useState("");
  const wanted = plain(query);
  const matches = (...texts: (string | undefined)[]) => !wanted || texts.some((t) => t && plain(t).includes(wanted));
  const inList = <T extends Word>(words: readonly T[]) => words.filter((w) => matches(w.word, w.means, w.printsAs));

  const tones = TONES.filter((t) => matches(t.word, t.means));
  const rows = STATUS_THINGS.filter((row) => matches(row.thing, ...row.words.map((w) => w.word)));
  const rules = MARK_RULES.filter((r) => matches(r.lead, r.means));
  // A thing's name finds its whole word list.
  const statuses = STATUS_THINGS.map((row) => ({
    thing: row.thing,
    words: matches(row.thing) ? row.words : row.words.filter((w) => matches(w.word, w.means)),
  })).filter((group) => group.words.length > 0);
  const endings = inList(REQUEST_ENDINGS);
  const who = inList(WHO_WORDS);
  const audit = inList(AUDIT_WORDS);
  const nothing = [tones, rows, rules, statuses, endings, who, audit].every((found) => found.length === 0);

  return (
    <section className="s1-content s1-gl">
      <header className="s1-ws-header s1-ws-top s1-gl__head">
        <div className="s1-gl__titles">
          <div className="s1-ws-header__id">
            <h1>Glossary</h1>
          </div>
          <p className="s1-gl__standard">“Prints as” is the export wording under {standard}</p>
        </div>
        <label className="s1-search s1-gl__search">
          <IconSearch aria-hidden />
          <input type="search" aria-label="Search" placeholder="Search" value={query} onChange={(e) => setQuery(e.target.value)} />
        </label>
      </header>

      <p className="s1-gl__empty" role="status">
        {nothing ? "No word matches. Try a shorter search." : null}
      </p>

      {tones.length > 0 ? (
        <Card title="Colour key">
          <p className="s1-gl__lead">Five colours. Each means the same thing on every page.</p>
          <ul className="s1-gl__list s1-gl__list--key">
            {tones.map((t) => (
              <Entry key={t.tone} mark={<StatusMark tone={t.tone} label={t.shape} title={t.word} />} word={t.word} means={t.means} />
            ))}
          </ul>
        </Card>
      ) : null}

      {rows.length > 0 || rules.length > 0 ? (
        <Card title="Status grid">
          {rows.length > 0 ? (
            // Focusable, so the keyboard can scroll the grid where it is wider than its card.
            <div className="s1-gl__scroll" role="group" aria-label="Status grid" tabIndex={0}>
              <table className="s1-table s1-gl__grid" aria-label="Status grid">
                <colgroup>
                  <col className="s1-gl__thingcol" />
                  {TONES.map((t) => (
                    <col key={t.tone} />
                  ))}
                  <col className="s1-gl__showscol" />
                </colgroup>
                <thead>
                  <tr>
                    <td />
                    {TONES.map((t) => (
                      <th key={t.tone} scope="col">
                        {t.word}
                      </th>
                    ))}
                    <th scope="col">
                      Shows on
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((row) => (
                    <tr key={row.thing}>
                      <th scope="row">{row.thing}</th>
                      {TONES.map((t) => {
                        const status = row.words.find((w) => w.tone === t.tone);
                        return (
                          <td key={t.tone}>
                            {status ? (
                              <span className="s1-gl__status">
                                <StatusMark tone={t.tone} />
                                <span>{status.word}</span>
                              </span>
                            ) : null}
                          </td>
                        );
                      })}
                      <td className="s1-gl__shows">{row.showsOn}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : null}
          {rules.length > 0 ? (
            <ul className="s1-gl__rules">
              {rules.map((r) => (
                <li key={r.lead}>
                  <strong>{r.lead}</strong> {r.means}
                </li>
              ))}
            </ul>
          ) : null}
        </Card>
      ) : null}

      {statuses.length > 0 ? (
        <Card title="Word list: statuses">
          <div className="s1-gl__groups">
            {statuses.map((group) => (
              <div key={group.thing} className="s1-gl__group">
                <h3>{group.thing}</h3>
                <ul className="s1-gl__list">
                  {group.words.map((w) => (
                    <Entry key={w.word} mark={<StatusMark tone={w.tone} />} word={w.word} means={w.means} />
                  ))}
                </ul>
              </div>
            ))}
          </div>
        </Card>
      ) : null}

      {endings.length > 0 ? (
        <Card title="Word list: how a request ended">
          <ul className="s1-gl__list s1-gl__list--columns">
            {endings.map((w) => (
              <Entry key={w.word} {...w} />
            ))}
          </ul>
        </Card>
      ) : null}

      {who.length > 0 ? (
        <Card title="Word list: who did it">
          <ul className="s1-gl__list s1-gl__list--columns s1-gl__list--who">
            {who.map(({ badge, ...w }) => (
              <Entry key={w.word} mark={badge ? <WhoMark badge={badge} /> : null} {...w} />
            ))}
          </ul>
        </Card>
      ) : null}

      {audit.length > 0 ? (
        <Card title="Word list: audit words">
          <ul className="s1-gl__list s1-gl__list--columns">
            {audit.map((w) => (
              <Entry key={w.word} {...w} />
            ))}
          </ul>
        </Card>
      ) : null}
    </section>
  );
}

function Card({ title, children }: { title: string; children: ReactNode }) {
  const id = useId();
  return (
    <section className="s1-gl__card" aria-labelledby={id}>
      <h2 id={id}>{title}</h2>
      {children}
    </section>
  );
}

/** One word with its meaning and, where the sheet gives one, its export wording. `mark` undefined: the list has no
 *  marks; null: this word has none, and keeps the space so the words line up. */
function Entry({ mark, word, means, printsAs }: Word & { mark?: ReactNode }) {
  return (
    <li className="s1-gl__entry">
      {mark === undefined ? null : <span className="s1-gl__slot">{mark}</span>}
      <div className="s1-gl__text">
        <span className="s1-gl__word">{word}</span>
        <span className="s1-gl__means">{means}</span>
        {printsAs ? <span className="s1-gl__prints">Prints as: {printsAs}</span> : null}
      </div>
    </li>
  );
}
