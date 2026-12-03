import { useEffect, useRef, useState } from "react";

import type { ApiClient } from "../api/client";
import { useTranslation } from "../i18n/i18n";
import { uploadFailure, type UploadFailure } from "../lib/uploadFailure";
import { PaperclipIcon, XIcon } from "./icons/Icons";

// File attachments for the composer (028, FR-005): upload one or more files (picker/drop) with a
// per-file status (uploading -> done/error); completed opaque references are reported to the
// parent and sent through the structured uploads field.
export interface Attachment {
  name: string;
  reference?: string;
  mediaType?: string;
  status: "uploading" | "done" | "error";
  /** Why the upload was rejected, when it was. */
  failure?: UploadFailure;
}

interface Props {
  client: ApiClient;
  value?: Attachment[];
  onChange: (items: Attachment[]) => void;
  /** The conversation cannot take a message: no new file can be attached. */
  disabled?: boolean;
}

function fill(sentence: string, values: Record<string, string>): string {
  return Object.entries(values).reduce((text, [name, value]) => text.replace(`{${name}}`, value), sentence);
}

export function Attachments({ client, value, onChange, disabled = false }: Props) {
  const { t } = useTranslation();
  const [items, setItems] = useState<Attachment[]>(value ?? []);
  const itemsRef = useRef<Attachment[]>(value ?? []);

  useEffect(() => {
    if (value) {
      itemsRef.current = value;
      setItems(value);
    }
  }, [value]);

  function commit(next: Attachment[]) {
    itemsRef.current = next;
    setItems(next);
    onChange(next);
  }

  async function add(fileList: FileList | null) {
    if (!fileList) return;
    for (const file of Array.from(fileList)) {
      const pending: Attachment = {
        name: file.name,
        mediaType: file.type,
        status: "uploading",
      };
      commit([...itemsRef.current, pending]);
      try {
        const result = await client.uploadFile(file);
        if (!itemsRef.current.includes(pending)) continue;
        commit(itemsRef.current.map((item) =>
          item === pending
            ? {
                name: result.name,
                reference: result.reference,
                mediaType: pending.mediaType,
                status: "done" as const,
              }
            : item,
        ));
      } catch (error) {
        if (!itemsRef.current.includes(pending)) continue;
        const failure = uploadFailure(error);
        commit(itemsRef.current.map((item) =>
          item === pending ? { ...item, status: "error" as const, failure } : item,
        ));
      }
    }
  }

  return (
    <div className="attachments">
      <label className="attach-button" aria-disabled={disabled || undefined}>
        <PaperclipIcon />
        <span>{t("composer.attach")}</span>
        <input
          type="file"
          multiple
          disabled={disabled}
          aria-label={t("attachment.attachLabel")}
          style={{ display: "none" }}
          onChange={(event) => void add(event.target.files)}
        />
      </label>
      {items.length > 0 && (
        <ul className="attachment-list">
          {items.map((item, index) => (
            <li key={index} className={`attachment attachment-${item.status}`}>
              <span className="attachment-name">{item.name}</span>
              {/* A failure reads as one phrase with its reason: "Failed: too large". */}
              <span className="attach-status">
                {t(item.failure ? "attachment.errorWithReason" : `attachment.${item.status}`)}
              </span>
              {item.failure ? (
                <span className="attach-reason" data-testid="attachment-reason">
                  {fill(t(item.failure.key), item.failure.values)}
                </span>
              ) : null}
              <button
                type="button"
                className="attachment-remove"
                aria-label={t("attachment.removeLabel").replace("{name}", item.name)}
                onClick={() => commit(items.filter((_, itemIndex) => itemIndex !== index))}
              >
                <XIcon />
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
