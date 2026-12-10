Subject: Your three questions about the price checker

Hi Mary,

Thanks for the questions. Taking them in order.

Can one garage see another garage's prices? No. The site works out who you are only from your login. There is no page where a customer number can be typed or changed, and each price is worked out on our server, not in the browser. I also wrote automated tests that try to break this, and they pass.

What if staff upload a wrong or broken file? Nothing changes until a member of staff checks a preview and confirms. A file that is clearly wrong, like a customer list, is refused. Bad rows are skipped and listed with the reason. Big changes, like many parts disappearing or prices jumping, show a warning that must be ticked first. Staff can undo the last upload by ticking a box and pressing Undo, and a history shows who changed what.

Is AI-written code safe? It's a fair worry. An AI helped me write it, but every line was reviewed, I can explain it, and 145 automated tests check it. A separate review step, where broken files were tested by hand, caught real mistakes, including one that could have deleted parts. All are fixed, and that one now has its own test.

Before it goes live we still need proper HTTPS hosting, regular backups, and an independent security check. The answer to your first question assumes HTTPS once it is hosted.

Kind regards,
Todor Aleksandrov
