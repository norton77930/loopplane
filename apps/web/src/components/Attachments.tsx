import type { ApiClient } from "../api/client";
import { useTranslation } from "../i18n/i18n";
import { uploadFailure, type UploadFailure } from "../lib/uploadFailure";
import { PaperclipIcon, XIcon } from "./icons/Icons";

// File attachments for the composer (028, FR-005): upload one or more files (picker/drop) with a
// per-file status (uploading -> done/error); completed opaque references are reported to the
// parent and sent through the structured uploads field.
export interface Attachment {
  /** One chosen file, the same before and after its upload ends. */
  id: number;
  name: string;
  reference?: string;
  mediaType?: string;
  status: "uploading" | "done" | "error";
  /** Why the upload was rejected, when it was. */
  failure?: UploadFailure;
}

interface Props {
  client: ApiClient;
  value: Attachment[];
  /**
   * Gets a change to make on the list, not a new list. The parent changes the list too (a
   * message takes files along, a failed send gives them back), so an upload that ends at the
   * same moment must not write over that.
   */
  onChange: (change: (items: Attachment[]) => Attachment[]) => void;
  /** The conversation cannot take a message: no new file can be attached. */
  disabled?: boolean;
}

let lastId = 0;

function fill(sentence: string, values: Record<string, string>): string {
  return Object.entries(values).reduce((text, [name, value]) => text.replace(`{${name}}`, value), sentence);
}

export function Attachments({ client, value, onChange, disabled = false }: Props) {
  const { t } = useTranslation();

  // A file that was removed while it uploaded is not in the list any more, and stays out.
  function settle(settled: Attachment) {
    onChange((items) => items.map((item) => (item.id === settled.id ? settled : item)));
  }

  async function add(fileList: FileList | null) {
    if (!fileList) return;
    for (const file of Array.from(fileList)) {
      const pending: Attachment = {
        id: ++lastId,
        name: file.name,
        mediaType: file.type,
        status: "uploading",
      };
      onChange((items) => [...items, pending]);
      try {
        const result = await client.uploadFile(file);
        settle({
          id: pending.id,
          name: result.name,
          reference: result.reference,
          mediaType: pending.mediaType,
          status: "done",
        });
      } catch (error) {
        settle({ ...pending, status: "error", failure: uploadFailure(error) });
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
      {value.length > 0 && (
        <ul className="attachment-list">
          {value.map((item) => (
            <li key={item.id} className={`attachment attachment-${item.status}`}>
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
                onClick={() => onChange((items) => items.filter((other) => other.id !== item.id))}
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
