#!/usr/bin/env bash
# Gather separate YouTube clips (mp4 + mp3) for reciters without a complete recitation online.
# Only videos naming the reciter in the title or channel are kept, one per surah/passage,
# so you get as much different Qur'an as possible. Anything already in the library is skipped.
#   bash tools/fetch_clips.sh            # download
#   bash tools/fetch_clips.sh --dry-run  # only list what each reciter would get
set -uo pipefail
cd "$(dirname "$0")/.."
EXTRA="$*"
clips() {   # clips "Display name" "match1|match2|..." "search1|search2|..."
  local name="$1" args=()
  IFS='|' read -ra M <<< "$2"; for m in "${M[@]}"; do args+=(--match "$m"); done
  IFS='|' read -ra S <<< "$3"; for q in "${S[@]}"; do args+=(--search "$q"); done
  bash tools/fetch_media.sh --yt-reciter "$name" "${args[@]}" --pause 4 $EXTRA
}

clips "Mahmoud Jamal" \
  "محمود جمال|Mahmoud Jamal|Mahmoud Gamal|Mahmood Jamal|Mahmood Gamal" \
  "محمود جمال تلاوة|محمود جمال سورة|Mahmoud Jamal Quran|Mahmoud Gamal recitation"

clips "Saud Al-Jumah" \
  "سعود الجمعه|سعود الجمعة|Saud Al Jumah|Saud Al Jummah|Saud Aljumah|Saud Al Juma" \
  "سعود الجمعة تلاوة|سعود الجمعة سورة|Saud Al Jumah Quran|Saud Al Jummah recitation"

clips "Musa Abuzaghleh" \
  "موسى ابو زغله|موسى ابوزغله|موسي ابو زغله|Musa Abuzaghleh|Musa Abu Zaghleh|Mousa Abuzaghleh|Musa Abuzagleh|Musa Abu Zaghlah" \
  "موسى أبو زغلة تلاوة|Musa Abuzaghleh|Musa Abuzaghleh Quran recitation|Mousa Abu Zaghleh surah"

clips "Ahmed Al-Amin" \
  "احمد الامين|Ahmed Al Amin|Ahmad Al Amin|Ahmed Alamin|Ahmad Alamin" \
  "القارئ أحمد الأمين تلاوة|أحمد الأمين سورة|Ahmed Al Amin Quran recitation|Ahmad Al Amin surah"

clips "Abdulrazzaq Bokar" \
  "عبدالرزاق بوكار|عبد الرزاق بوكار|Abdulrazzaq Bokar|Abdulrazaq Bokar|Abdul Razzaq Bokar|Abdurrazaq Bokar" \
  "عبدالرزاق بوكار|عبدالرزاق بوكار تلاوة|Abdulrazzaq Bokar Quran|Abdulrazaq Bokar recitation"

clips "Ahmad Salih Rajab" \
  "احمد صالح رجب|Ahmad Saleh Rajab|Ahmed Saleh Rajab|Ahmad Salih Rajab|Ahmed Salih Rajab|Ahmed Saleh Rajeb" \
  "أحمد صالح رجب تلاوة|أحمد صالح رجب سورة|Ahmad Saleh Rajab Quran|Ahmed Saleh Rajab recitation"

clips "Abdullah Al-Maliki" \
  "عبدالله المالكي|عبد الله المالكي|Abdullah Al Maliki|Abdullah Almaliki|Abdallah Al Maliki" \
  "عبدالله المالكي تلاوة|عبدالله المالكي سورة|Abdullah Al Maliki Quran|Abdullah Almaliki recitation"

clips "Rizgar Al-Kurdi" \
  "رزكار|رزگار|Rizgar|Rezgar|Rizkar|Rezkar" \
  "رزكار الكردي|رزكار الكردي تلاوة|Rizgar Al Kurdi Quran|Rezgar recitation"

clips "Muhammad Mahmoud Al-Darouqi" \
  "الدروقي|Darouqi|Darouki|Daruqi|Droqi" \
  "محمد محمود الدروقي|الشيخ محمد محمود الدروقي تلاوة|Mohamed Mahmoud Darouqi Quran"

clips "Rashid Al-Arkani" \
  "راشد الاركاني|Rashid Al Arkani|Rashid Arkani|Rashed Al Arkani|Rashid Alarkani" \
  "راشد الاركاني تلاوة|راشد الأركاني سورة|Rashid Al Arkani Quran|Rashid Arkani recitation"

clips "Muhammad Huwayyij" \
  "محمد هويج|محمد الهويج|Muhammad Huwayyij|Mohammed Huwaij|Muhammad Huwaij|Mohamed Hwaij" \
  "محمد هويج تلاوة|محمد الهويج سورة|Muhammad Huwayyij Quran|Mohammed Huwaij recitation"

# Fill gaps for reciters whose collections are only partial
clips "Izz al-Din Al-Awami" \
  "عز الدين العوامي|عزالدين العوامي|عز العوامي|Ezz Alawami|Izz Al Awami|Izzuddin Alawami|Ezz Eldin Alawami" \
  "عزالدين العوامي تلاوة|عز الدين العوامي سورة|Ezz Alawami Quran"

clips "Younes Aswelis" \
  "يونس اسويلص|Younes Aswelis|Yunus Aswailis|Younes Souilass|Younes Asweles" \
  "يونس اسويلص تلاوة|Younes Aswelis Quran|Yunus Aswailis recitation"

clips "Salman Al-Mutairi" \
  "سلمان المطيري|Salman Al Mutairi|Salman Almutairi|Salman Obaid Al Mutairi" \
  "سلمان المطيري تلاوة|سلمان عبيد المطيري سورة|Salman Al Mutairi Quran"
