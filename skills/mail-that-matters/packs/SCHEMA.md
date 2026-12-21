# Importance packs: the format

A pack is one JSON file in this folder. It tells mail-that-matters which kinds of mail matter
(a declined payment, a suspended account, a boleto) so they are never thrown away. You can write
your own in five minutes: copy a pack, change the words, run `python -I scripts/mtm.py packs test`.

The file name is the pack name: `my-shop.json` holds `"name": "my-shop"`.

```json
{
  "name": "my-shop",
  "version": 1,
  "description": "Orders and refunds for my shop.",
  "category": "shop",
  "brands": [{"name": "Example Shop", "domains": ["example.com"]}],
  "rules": [
    {
      "id": "refund-failed",
      "weight": 4,
      "from_domains": ["example.com"],
      "subject_any": ["refund failed", "refund was declined"],
      "body_any": []
    }
  ],
  "examples": {
    "match": [
      {"from": "Shop <orders@example.com>", "subject": "Refund failed for order 12", "body": "", "rule": "refund-failed"},
      {"from": "orders@example.com", "subject": "Your refund was declined", "body": "", "rule": "refund-failed"},
      {"from": "orders@shop.example.com", "subject": "REFUND FAILED", "body": "", "rule": "refund-failed"}
    ],
    "ignore": [
      {"from": "orders@example.com", "subject": "Your order has shipped", "body": ""},
      {"from": "news@example.org", "subject": "Refund failed? Our tips", "body": ""}
    ]
  }
}
```

## Fields

| Field | Required | Meaning |
|---|---|---|
| `name` | yes | Lowercase letters, digits and dashes, up to 40. Equals the file name without `.json`. |
| `version` | yes | A whole number, 1 or more. Raise it when you change the rules. |
| `description` | yes | One sentence for `packs list`. |
| `category` | yes | A short label, for example `ads`, `country`, `general`. |
| `brands` | no | Names and their own domains. The sender check uses them to catch a display name or a look-alike domain that imitates a brand. Each brand needs at least one domain. |
| `rules` | yes | At least one rule. |
| `examples` | yes | At least 3 `match` and 2 `ignore` examples. They are the pack's tests. |

Any other field is an error, so a typo such as `subject_anny` is caught instead of silently doing nothing.

### A rule

| Field | Meaning |
|---|---|
| `id` | Unique in the pack. Lowercase letters, digits and dashes. |
| `weight` | A whole number from 1 (nice to know) to 5 (never miss it). |
| `from_domains` | The sender's domain must be one of these, or a subdomain of one. |
| `subject_any` | Any of these phrases appears in the subject. |
| `body_any` | Any of these phrases appears in the body (first 200,000 characters). |

A rule matches when **every field that is not empty** matches. A rule needs at least one non-empty
field among `from_domains`, `subject_any`, `body_any`.

### How matching works

- **Phrases are whole words.** Case, accents and punctuation are ignored, and a phrase must appear
  as a run of whole words in that order. `pix` matches "Pix recebido" and "chave-pix" but not
  "Pixel". `payment declined` does not match "declined payment" or "payment was declined"; list
  each form you want. Plural and other forms are separate phrases too (`boleto`, `boletos`).
  A phrase has 1 to 8 words.
- **Domains match by whole labels.** `gov.br` matches `gov.br` and `receita.fazenda.gov.br`, never
  `evilgov.br` or `gov.br.example.net`. A domain needs a name and an ending (`example.com`, not `com`).
- **The sender must be one clear address.** A From value with several addresses matches no domain.

### Examples

Each example has `from`, `subject` and optionally `body`.

- `match` examples also name the `rule` that must match (other rules may match too).
- `ignore` examples must match **no** rule of the pack. Put the near misses here: the same words from
  another domain, or a look-alike word.

`packs test` runs every example of every pack and exits 1 when one fails. Continuous integration runs it.

### Keep packs generic

Packs are public data. Use `example.com`, `example.org` and `example.net` for senders in examples;
real brand domains only where the pack is about that brand. Never put names, addresses or
anything private in a pack.

## Em português

Um pacote é um arquivo JSON nesta pasta. O nome do arquivo é o nome do pacote. Uma regra casa quando
todos os campos não vazios casam. Frases casam por palavras inteiras, sem acento e sem diferenciar
maiúsculas ("pix" não casa com "pixel"; "boleto" e "boletos" são frases diferentes). Domínios casam por
rótulos inteiros ("gov.br" casa com "receita.fazenda.gov.br"). Copie um pacote, troque as palavras e
rode `python -I scripts/mtm.py packs test`.
