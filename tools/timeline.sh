#!/bin/zsh
# يعرض سجل عدد تحميلات صيغة مع الوقت (من المستودع الخاص sigha-stats)
gh api repos/amjad6489/sigha-stats/contents/downloads.csv -H "Accept: application/vnd.github.raw" | column -t -s,
