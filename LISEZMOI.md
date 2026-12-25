# La Voix du Ch'Nord

Revue de presse personnelle : l'actualité France et International, avec les thèmes géopolitique, économie et culture.
Aucun lien avec le quotidien La Voix du Nord.

## Comment les résumés sont faits
Chaque journal publie dans son flux un titre et une courte présentation (30 à 60 mots). L'appli reconnaît les articles
qui parlent du même sujet et réunit ces présentations, signées et reliées à l'article, jusqu'à environ 300 mots.
Rien n'est inventé ni réécrit. Un sujet traité par un seul journal reste donc court.

## Fichiers
- `server.py` : journaux (`FEEDS`), longueur visée (`WORDS`), équilibre des thèmes (`DAILY_THEMES`, `WEEK_THEMES`).
- `index.html` : l'écran. `sw.js` : ouverture sans réseau. `icone.svg` / `icon.png` : le logo (église Saint-Druon de Sebourg).
- `.github/workflows/chnord.yml` : GitHub refait la revue toutes les heures.

## Essayer sur le Mac
    python3 server.py    # http://localhost:8001

« Cette semaine » garde les grands sujets des 7 derniers jours glissants. L'archive est relue sur le site à chaque heure.
GitHub suspend la mise à jour après 60 jours sans modification du dépôt : la réactiver dans l'onglet Actions.
