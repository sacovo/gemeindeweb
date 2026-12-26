"""Runs in a process of its own, with limits, and without Django. Broken or hostile input ends here.

child.py pdf MAX_PAGES MAX_CHARS   a PDF on stdin, JSON on stdout
child.py names FOLDER              one JSON string per line on stdin, one list of positions per line on stdout
"""

import json
import resource
import sys


def limit(memory, seconds):
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
    resource.setrlimit(resource.RLIMIT_CPU, (seconds, seconds))
    if memory:
        resource.setrlimit(resource.RLIMIT_AS, (memory, memory))


def read_pdf(max_pages, max_chars):
    import io

    from pypdf import PdfReader

    limit(memory=700 * 1024**2, seconds=30)
    reader = PdfReader(io.BytesIO(sys.stdin.buffer.read()))
    if reader.is_encrypted and not reader.decrypt(""):
        return {"error": "encrypted"}
    pages = len(reader.pages)
    texts, unreadable, size = [], 0, 0
    for number in range(min(pages, max_pages)):
        try:
            text = reader.pages[number].extract_text()
        except MemoryError:
            raise
        except Exception:
            text = ""
        # A scanned page has no text, or only a stamp or page number.
        if sum(c.isalpha() for c in text) < 25:
            unreadable += 1
        texts.append(text)
        size += len(text)
        if size > max_chars:
            break
    return {"text": "\n\n".join(texts)[:max_chars], "pages": pages, "read": len(texts), "unreadable": unreadable}


def load_names(folder):
    import numpy as np
    import onnxruntime
    from tokenizers import Tokenizer

    options = onnxruntime.SessionOptions()
    options.intra_op_num_threads = 2
    options.inter_op_num_threads = 1
    options.enable_cpu_mem_arena = False
    session = onnxruntime.InferenceSession(f"{folder}/model.onnx", options, providers=["CPUExecutionProvider"])
    inputs = {i.name for i in session.get_inputs()}
    tokenizer = Tokenizer.from_file(f"{folder}/tokenizer.json")
    tokenizer.no_padding()
    tokenizer.no_truncation()
    with open(f"{folder}/config.json", encoding="utf-8") as file:
        labels = json.load(file)["id2label"]
    persons = [int(number) for number, label in labels.items() if label.endswith("PER")]
    begin, stop = tokenizer.token_to_id("[CLS]"), tokenizer.token_to_id("[SEP]")
    size, overlap = 400, 50

    def names(text):
        encoding = tokenizer.encode(text, add_special_tokens=False)
        score = np.zeros(len(encoding.ids))
        for start in range(0, len(encoding.ids), size - overlap):
            part = encoding.ids[start : start + size]
            ids = np.array([[begin, *part, stop]], dtype=np.int64)
            feed = {"input_ids": ids, "attention_mask": np.ones_like(ids), "token_type_ids": np.zeros_like(ids)}
            logits = session.run(None, {k: v for k, v in feed.items() if k in inputs})[0][0][1:-1]
            odds = np.exp(logits - logits.max(-1, keepdims=True))
            person = odds[:, persons].sum(-1) / odds.sum(-1)
            score[start : start + len(part)] = np.maximum(score[start : start + len(part)], person)
            if start + size >= len(encoding.ids):
                break
        spans = []
        for (first, last), value in zip(encoding.offsets, score, strict=True):
            if value < 0.5:
                continue
            while first > 0 and text[first - 1].isalpha():
                first -= 1
            while last < len(text) and text[last].isalpha():
                last += 1
            # Inside one line: a table has a person in every row.
            if spans and first <= spans[-1][1] + 2 and "\n" not in text[spans[-1][1] : first]:
                spans[-1][1] = max(last, spans[-1][1])
            else:
                spans.append([first, last])
        return spans

    return names


if __name__ == "__main__":
    if sys.argv[1] == "pdf":
        try:
            result = read_pdf(int(sys.argv[2]), int(sys.argv[3]))
        except (Exception, RecursionError):
            result = {"error": "broken"}
        sys.stdout.write(json.dumps(result))
    else:
        limit(memory=0, seconds=3600)
        find_names = load_names(sys.argv[2])
        for line in sys.stdin:
            sys.stdout.write(json.dumps(find_names(json.loads(line))) + "\n")
            sys.stdout.flush()
