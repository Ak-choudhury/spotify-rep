#!/usr/bin/env bash
# Fetch every reciter we found a source for, one after another. Safe to re-run:
# anything already in the library (even renamed) is skipped.
#   bash tools/fetch_reciters.sh            # everything
#   bash tools/fetch_reciters.sh --dry-run  # just show what would be fetched
set -uo pipefail
cd "$(dirname "$0")/.."
F="bash tools/fetch_media.sh $*"

# Complete recitations (114 surahs) from mp3quran.net
$F --artist "Abdullah Al-Qarafi"       --mp3quran 10914
$F --artist "Abdulrahman Al-Majed"     --mp3quran 236
$F --artist "Wadee Al-Yamani"          --mp3quran 219
$F --artist "Mohammed Khalil Al-Qari"  --mp3quran 229
$F --artist "Mukhtar Al-Hajj"          --mp3quran 283
$F --artist "Faisal Al-Hajri"          --mp3quran 307

# archive.org collections (the files surahquran.com plays)
$F --artist "Anas Al-Mayman"           --archive alfirdwsiy1433_22_201812
$F --artist "Salman Al-Mutairi"        --archive salman-obaid-al-mutairi
$F --artist "Younes Aswelis"           --archive 002_20221104_20221104_1827

# YouTube (mp4 + mp3)
$F --artist "Izz al-Din Al-Awami"      "https://www.youtube.com/playlist?list=PLyHAR7E0q6Fv8thc3W569T_OcfX8tAHF_"
$F --artist "Abdulrahman Al-Majed"     "https://www.youtube.com/watch?v=KKFNF9Q6tnc"
