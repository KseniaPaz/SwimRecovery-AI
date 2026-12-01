for fname in ["knowledge.py", "bot.py"]:
    text = open(fname, encoding="utf-8").read().replace("\xa0", " ")
    open(fname, "w", encoding="utf-8").write(text)

import bot, asyncio
asyncio.run(bot.main())
