-- essay/filters/pending.lua
-- Pandoc Lua filter: render [text]{.pending} spans as visible red,
-- bracketed placeholders (results that do not exist yet). The essay build
-- refuses a --strict build while any remain (analysis/essay.py).

function Span(el)
  if not el.classes:includes("pending") then
    return nil
  end
  if FORMAT:match("latex") then
    local open = pandoc.RawInline("latex", "\\textcolor{pendingred}{\\textbf{[")
    local close = pandoc.RawInline("latex", "]}}")
    local out = { open }
    for _, x in ipairs(el.content) do table.insert(out, x) end
    table.insert(out, close)
    return out
  end
  local out = { pandoc.Str("[") }
  for _, x in ipairs(el.content) do table.insert(out, x) end
  table.insert(out, pandoc.Str("]"))
  return pandoc.Strong(out)
end
