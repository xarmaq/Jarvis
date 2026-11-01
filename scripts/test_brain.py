import asyncio, sys, time
sys.path.insert(0, "core")
from brain import Brain
async def main():
    b = Brain(); await b.warm()
    for text, lang in [("Сколько сейчас времени?", "ru"), ("Как дела, Джарвис?", "ru"), ("What can you do?", "en"),
                       ("Сверни окно блокнота", "ru"), ("Расскажи анекдот", "ru")]:
        t = time.time(); said = []
        def ui(s, **kw):
            if s == "acting": print("  TOOL", kw.get("tool"), kw.get("args"))
        async def confirm(q, detail=None): print("  CONFIRM?", q); return False
        await b.run(text, lang, said.append, ui, confirm)
        print(f"> {text} [{time.time()-t:.2f}s]\n  SAY: {' | '.join(said)}")
asyncio.run(main())
