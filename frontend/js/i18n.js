// Translations. Each row: [English, Deutsch, Français, Español, Nederlands].
// h() translates string children of buttons, headings, labels, table headers, options and links,
// plus placeholder/title attributes, by exact English text; anything not listed stays English.
// Elements with translate="no" (file and folder names) are never touched.
// To add a language: add it to LANGS and one more column to every row (empty string = keep English).
const LANGS = { en: "English", de: "Deutsch", fr: "Français", es: "Español", nl: "Nederlands" };
const I18N_ROWS = [
  // desktop, sign-in, menus
  ["Sign in", "Anmelden", "Se connecter", "Iniciar sesión", "Aanmelden"],
  ["Username", "Benutzername", "Nom d'utilisateur", "Usuario", "Gebruikersnaam"],
  ["Password", "Passwort", "Mot de passe", "Contraseña", "Wachtwoord"],
  ["Personal settings", "Persönliche Einstellungen", "Paramètres personnels", "Ajustes personales", "Persoonlijke instellingen"],
  ["Restart", "Neu starten", "Redémarrer", "Reiniciar", "Opnieuw opstarten"],
  ["Shut down", "Herunterfahren", "Éteindre", "Apagar", "Afsluiten"],
  ["Sign out", "Abmelden", "Se déconnecter", "Cerrar sesión", "Afmelden"],
  ["Main menu", "Hauptmenü", "Menu principal", "Menú principal", "Hoofdmenu"],
  ["External devices", "Externe Geräte", "Périphériques externes", "Dispositivos externos", "Externe apparaten"],
  ["Minimise", "Minimieren", "Réduire", "Minimizar", "Minimaliseren"],
  ["Maximise", "Maximieren", "Agrandir", "Maximizar", "Maximaliseren"],
  ["Close", "Schließen", "Fermer", "Cerrar", "Sluiten"],
  // app names
  ["File Station", "File Station", "File Station", "File Station", "File Station"],
  ["Storage Manager", "Speicher-Manager", "Gestionnaire de stockage", "Administrador de almacenamiento", "Opslagbeheer"],
  ["Control Panel", "Systemsteuerung", "Panneau de configuration", "Panel de control", "Configuratiescherm"],
  ["Package Center", "Paket-Zentrum", "Centre de paquets", "Centro de paquetes", "Pakketcentrum"],
  ["Container Manager", "Container-Manager", "Gestionnaire de conteneurs", "Administrador de contenedores", "Containerbeheer"],
  ["Backup", "Datensicherung", "Sauvegarde", "Copia de seguridad", "Back-up"],
  ["Snapshots", "Snapshots", "Instantanés", "Instantáneas", "Snapshots"],
  ["Resource Monitor", "Ressourcen-Monitor", "Moniteur de ressources", "Monitor de recursos", "Bronnenmonitor"],
  ["Web Station", "Web Station", "Web Station", "Web Station", "Web Station"],
  ["Personal", "Persönlich", "Personnel", "Personal", "Persoonlijk"],
  // common buttons
  ["OK", "OK", "OK", "Aceptar", "OK"],
  ["Cancel", "Abbrechen", "Annuler", "Cancelar", "Annuleren"],
  ["Save", "Speichern", "Enregistrer", "Guardar", "Opslaan"],
  ["Apply", "Übernehmen", "Appliquer", "Aplicar", "Toepassen"],
  ["Create", "Erstellen", "Créer", "Crear", "Maken"],
  ["+ Create", "+ Erstellen", "+ Créer", "+ Crear", "+ Maken"],
  ["Edit", "Bearbeiten", "Modifier", "Editar", "Bewerken"],
  ["Delete", "Löschen", "Supprimer", "Eliminar", "Verwijderen"],
  ["Remove", "Entfernen", "Retirer", "Quitar", "Verwijderen"],
  ["Add", "Hinzufügen", "Ajouter", "Añadir", "Toevoegen"],
  ["Open", "Öffnen", "Ouvrir", "Abrir", "Openen"],
  ["Done", "Fertig", "Terminé", "Hecho", "Klaar"],
  ["Next", "Weiter", "Suivant", "Siguiente", "Volgende"],
  ["Finish", "Fertigstellen", "Terminer", "Finalizar", "Voltooien"],
  ["← Back", "← Zurück", "← Retour", "← Atrás", "← Terug"],
  ["Back", "Zurück", "Précédent", "Atrás", "Terug"],
  ["Scenes", "Szenen", "Scènes", "Escenas", "Scènes"],
  ["Subtitles", "Untertitel", "Sous-titres", "Subtítulos", "Ondertitels"],
  ["Your browser can't play this video here - use Download and play it with a player like VLC.", "Ihr Browser kann dieses Video hier nicht abspielen - laden Sie es herunter und spielen Sie es mit einem Player wie VLC ab.", "Votre navigateur ne peut pas lire cette vidéo ici - téléchargez-la et lisez-la avec un lecteur comme VLC.", "Su navegador no puede reproducir este vídeo aquí: descárguelo y reprodúzcalo con un reproductor como VLC.", "Uw browser kan deze video hier niet afspelen - download hem en speel hem af met een speler zoals VLC."],
  ["Forward", "Vorwärts", "Suivant", "Adelante", "Vooruit"],
  ["Refresh", "Aktualisieren", "Actualiser", "Actualizar", "Vernieuwen"],
  ["⟳ Refresh", "⟳ Aktualisieren", "⟳ Actualiser", "⟳ Actualizar", "⟳ Vernieuwen"],
  ["Search", "Suchen", "Rechercher", "Buscar", "Zoeken"],
  ["Settings", "Einstellungen", "Paramètres", "Ajustes", "Instellingen"],
  ["Install", "Installieren", "Installer", "Instalar", "Installeren"],
  ["Uninstall", "Deinstallieren", "Désinstaller", "Desinstalar", "Verwijderen"],
  ["Update", "Aktualisieren", "Mettre à jour", "Actualizar", "Bijwerken"],
  ["Update now", "Jetzt aktualisieren", "Mettre à jour maintenant", "Actualizar ahora", "Nu bijwerken"],
  ["Start", "Starten", "Démarrer", "Iniciar", "Starten"],
  ["Stop", "Stoppen", "Arrêter", "Detener", "Stoppen"],
  ["Run", "Ausführen", "Exécuter", "Ejecutar", "Uitvoeren"],
  ["Run now", "Jetzt ausführen", "Exécuter maintenant", "Ejecutar ahora", "Nu uitvoeren"],
  ["Enable", "Aktivieren", "Activer", "Activar", "Inschakelen"],
  ["Disable", "Deaktivieren", "Désactiver", "Desactivar", "Uitschakelen"],
  ["Restore", "Wiederherstellen", "Restaurer", "Restaurar", "Herstellen"],
  ["Download", "Herunterladen", "Télécharger", "Descargar", "Downloaden"],
  ["Upload", "Hochladen", "Envoyer", "Subir", "Uploaden"],
  ["Rename", "Umbenennen", "Renommer", "Renombrar", "Naam wijzigen"],
  ["Copy", "Kopieren", "Copier", "Copiar", "Kopiëren"],
  ["Cut", "Ausschneiden", "Couper", "Cortar", "Knippen"],
  ["Paste", "Einfügen", "Coller", "Pegar", "Plakken"],
  ["Properties", "Eigenschaften", "Propriétés", "Propiedades", "Eigenschappen"],
  ["Details", "Details", "Détails", "Detalles", "Details"],
  ["More", "Mehr", "Plus", "Más", "Meer"],
  ["View log", "Protokoll anzeigen", "Voir le journal", "Ver registro", "Logboek bekijken"],
  ["Verify", "Bestätigen", "Vérifier", "Verificar", "Verifiëren"],
  ["Info", "Info", "Infos", "Información", "Info"],
  // common words / table headers
  ["Name", "Name", "Nom", "Nombre", "Naam"],
  ["Description", "Beschreibung", "Description", "Descripción", "Beschrijving"],
  ["Status", "Status", "État", "Estado", "Status"],
  ["Size", "Größe", "Taille", "Tamaño", "Grootte"],
  ["Type", "Typ", "Type", "Tipo", "Type"],
  ["Location", "Ort", "Emplacement", "Ubicación", "Locatie"],
  ["Folder", "Ordner", "Dossier", "Carpeta", "Map"],
  ["Created", "Erstellt", "Créé", "Creado", "Gemaakt"],
  ["Schedule", "Zeitplan", "Planification", "Programación", "Planning"],
  ["Destination", "Ziel", "Destination", "Destino", "Bestemming"],
  ["Access", "Zugriff", "Accès", "Acceso", "Toegang"],
  ["User", "Benutzer", "Utilisateur", "Usuario", "Gebruiker"],
  ["Groups", "Gruppen", "Groupes", "Grupos", "Groepen"],
  ["Full name", "Vollständiger Name", "Nom complet", "Nombre completo", "Volledige naam"],
  ["Mode", "Modus", "Mode", "Modo", "Modus"],
  ["Model", "Modell", "Modèle", "Modelo", "Model"],
  ["Role", "Rolle", "Rôle", "Función", "Rol"],
  ["Capacity", "Kapazität", "Capacité", "Capacidad", "Capaciteit"],
  ["Drive", "Laufwerk", "Disque", "Unidad", "Schijf"],
  ["Drives", "Laufwerke", "Disques", "Unidades", "Schijven"],
  ["File system", "Dateisystem", "Système de fichiers", "Sistema de archivos", "Bestandssysteem"],
  ["Image", "Image", "Image", "Imagen", "Image"],
  ["Images", "Images", "Images", "Imágenes", "Images"],
  ["Ports", "Ports", "Ports", "Puertos", "Poorten"],
  ["Memory", "Arbeitsspeicher", "Mémoire", "Memoria", "Geheugen"],
  ["Network", "Netzwerk", "Réseau", "Red", "Netwerk"],
  ["Advanced", "Erweitert", "Avancé", "Avanzado", "Geavanceerd"],
  ["Overview", "Übersicht", "Vue d'ensemble", "Vista general", "Overzicht"],
  ["General", "Allgemein", "Général", "General", "Algemeen"],
  ["Security", "Sicherheit", "Sécurité", "Seguridad", "Beveiliging"],
  ["Notifications", "Benachrichtigungen", "Notifications", "Notificaciones", "Meldingen"],
  ["Certificate", "Zertifikat", "Certificat", "Certificado", "Certificaat"],
  ["Private key", "Privater Schlüssel", "Clé privée", "Clave privada", "Privésleutel"],
  ["Address", "Adresse", "Adresse", "Dirección", "Adres"],
  ["Running", "Läuft", "En cours", "En ejecución", "Actief"],
  ["Stopped", "Gestoppt", "Arrêté", "Detenido", "Gestopt"],
  ["Installed", "Installiert", "Installé", "Instalado", "Geïnstalleerd"],
  ["Failed", "Fehlgeschlagen", "Échec", "Error", "Mislukt"],
  ["Healthy", "Fehlerfrei", "Sain", "Correcto", "Gezond"],
  ["Attention needed", "Aufmerksamkeit erforderlich", "Attention requise", "Requiere atención", "Aandacht nodig"],
  ["On", "Ein", "Activé", "Activado", "Aan"],
  ["Off", "Aus", "Désactivé", "Desactivado", "Uit"],
  ["Never", "Nie", "Jamais", "Nunca", "Nooit"],
  ["Always", "Immer", "Toujours", "Siempre", "Altijd"],
  ["None", "Keine", "Aucun", "Ninguno", "Geen"],
  ["Now", "Jetzt", "Maintenant", "Ahora", "Nu"],
  // Control Panel
  ["‹ All settings", "‹ Alle Einstellungen", "‹ Tous les paramètres", "‹ Todos los ajustes", "‹ Alle instellingen"],
  ["File Sharing", "Dateifreigabe", "Partage de fichiers", "Compartir archivos", "Bestanden delen"],
  ["Connectivity", "Verbindung", "Connectivité", "Conectividad", "Connectiviteit"],
  ["System", "System", "Système", "Sistema", "Systeem"],
  ["Shared Folders", "Freigegebene Ordner", "Dossiers partagés", "Carpetas compartidas", "Gedeelde mappen"],
  ["Shared Folder", "Freigegebener Ordner", "Dossier partagé", "Carpeta compartida", "Gedeelde map"],
  ["Shared folder", "Freigegebener Ordner", "Dossier partagé", "Carpeta compartida", "Gedeelde map"],
  ["Create shared folder", "Freigegebenen Ordner erstellen", "Créer un dossier partagé", "Crear carpeta compartida", "Gedeelde map maken"],
  ["Recycle bin", "Papierkorb", "Corbeille", "Papelera", "Prullenbak"],
  ["File Services", "Dateidienste", "Services de fichiers", "Servicios de archivos", "Bestandsservices"],
  ["Users & Groups", "Benutzer & Gruppen", "Utilisateurs et groupes", "Usuarios y grupos", "Gebruikers en groepen"],
  ["Add user", "Benutzer hinzufügen", "Ajouter un utilisateur", "Añadir usuario", "Gebruiker toevoegen"],
  ["Info Center", "Info-Center", "Centre d'infos", "Centro de información", "Infocentrum"],
  ["Server name", "Servername", "Nom du serveur", "Nombre del servidor", "Servernaam"],
  ["Time zone", "Zeitzone", "Fuseau horaire", "Zona horaria", "Tijdzone"],
  ["Run setup wizard again", "Einrichtungsassistent erneut ausführen", "Relancer l'assistant de configuration", "Volver a ejecutar el asistente", "Installatiewizard opnieuw uitvoeren"],
  ["2-step verification", "Bestätigung in zwei Schritten", "Validation en deux étapes", "Verificación en dos pasos", "Verificatie in twee stappen"],
  ["Use your own certificate", "Eigenes Zertifikat verwenden", "Utiliser votre propre certificat", "Usar su propio certificado", "Eigen certificaat gebruiken"],
  ["Recent alerts", "Letzte Warnungen", "Alertes récentes", "Alertas recientes", "Recente waarschuwingen"],
  ["External Devices", "Externe Geräte", "Périphériques externes", "Dispositivos externos", "Externe apparaten"],
  ["Update & Restore", "Aktualisieren & Wiederherstellen", "Mise à jour et restauration", "Actualizar y restaurar", "Bijwerken en herstellen"],
  ["Debian system updates", "Debian-Systemupdates", "Mises à jour système Debian", "Actualizaciones de Debian", "Debian-systeemupdates"],
  ["Check again", "Erneut prüfen", "Vérifier à nouveau", "Comprobar de nuevo", "Opnieuw controleren"],
  ["Time Machine (Mac backups)", "Time Machine (Mac-Backups)", "Time Machine (sauvegardes Mac)", "Time Machine (copias de Mac)", "Time Machine (Mac-back-ups)"],
  ["Address / subnet", "Adresse / Subnetz", "Adresse / sous-réseau", "Dirección / subred", "Adres / subnet"],
  ["Gateway (router)", "Gateway (Router)", "Passerelle (routeur)", "Puerta de enlace (router)", "Gateway (router)"],
  ["DNS servers", "DNS-Server", "Serveurs DNS", "Servidores DNS", "DNS-servers"],
  ["Get an address automatically (DHCP)", "Adresse automatisch beziehen (DHCP)", "Obtenir une adresse automatiquement (DHCP)", "Obtener dirección automáticamente (DHCP)", "Automatisch een adres krijgen (DHCP)"],
  ["Use a fixed address", "Feste Adresse verwenden", "Utiliser une adresse fixe", "Usar una dirección fija", "Vast adres gebruiken"],
  ["No IPv4 address", "Keine IPv4-Adresse", "Pas d'adresse IPv4", "Sin dirección IPv4", "Geen IPv4-adres"],
  ["+ Add VLAN", "+ VLAN hinzufügen", "+ Ajouter un VLAN", "+ Añadir VLAN", "+ VLAN toevoegen"],
  ["+ Create link aggregation (bond)", "+ Link-Aggregation erstellen (Bond)", "+ Créer une agrégation de liens", "+ Crear agregación de enlaces", "+ Linkaggregatie maken (bond)"],
  ["Applying network settings…", "Netzwerkeinstellungen werden übernommen…", "Application des paramètres réseau…", "Aplicando la configuración de red…", "Netwerkinstellingen toepassen…"],
  ["Enabled", "Aktiviert", "Activé", "Activado", "Ingeschakeld"],
  // Storage
  ["Storage", "Speicher", "Stockage", "Almacenamiento", "Opslag"],
  ["Storage Pools", "Speicherpools", "Groupes de stockage", "Grupos de almacenamiento", "Opslagpools"],
  ["Create storage pool", "Speicherpool erstellen", "Créer un groupe de stockage", "Crear grupo de almacenamiento", "Opslagpool maken"],
  ["No storage yet", "Noch kein Speicher", "Pas encore de stockage", "Aún no hay almacenamiento", "Nog geen opslag"],
  ["Add drive", "Laufwerk hinzufügen", "Ajouter un disque", "Añadir unidad", "Schijf toevoegen"],
  ["Add hot spare", "Hot Spare hinzufügen", "Ajouter un disque de secours", "Añadir disco de reserva", "Hot spare toevoegen"],
  ["Repair", "Reparieren", "Réparer", "Reparar", "Repareren"],
  ["Data scrubbing", "Datenbereinigung", "Nettoyage des données", "Limpieza de datos", "Gegevensopschoning"],
  ["SSD cache", "SSD-Cache", "Cache SSD", "Caché SSD", "SSD-cache"],
  ["Create SSD cache", "SSD-Cache erstellen", "Créer un cache SSD", "Crear caché SSD", "SSD-cache maken"],
  ["Remove SSD cache", "SSD-Cache entfernen", "Retirer le cache SSD", "Quitar caché SSD", "SSD-cache verwijderen"],
  ["Read-only cache", "Schreibgeschützter Cache", "Cache en lecture seule", "Caché de solo lectura", "Alleen-lezen-cache"],
  ["Read-write cache", "Lese-/Schreib-Cache", "Cache en lecture-écriture", "Caché de lectura y escritura", "Lees-schrijfcache"],
  ["Read-only", "Schreibgeschützt", "Lecture seule", "Solo lectura", "Alleen-lezen"],
  ["Read-write", "Lesen/Schreiben", "Lecture-écriture", "Lectura y escritura", "Lezen-schrijven"],
  ["Erase drives", "Laufwerke löschen", "Effacer les disques", "Borrar unidades", "Schijven wissen"],
  ["Erase", "Löschen", "Effacer", "Borrar", "Wissen"],
  ["Import", "Importieren", "Importer", "Importar", "Importeren"],
  ["Go to Drives", "Zu den Laufwerken", "Aller aux disques", "Ir a Unidades", "Naar schijven"],
  ["Every month (recommended)", "Monatlich (empfohlen)", "Chaque mois (recommandé)", "Cada mes (recomendado)", "Elke maand (aanbevolen)"],
  ["Every 3 months", "Alle 3 Monate", "Tous les 3 mois", "Cada 3 meses", "Elke 3 maanden"],
  ["Every hour", "Stündlich", "Toutes les heures", "Cada hora", "Elk uur"],
  ["Every day", "Täglich", "Tous les jours", "Cada día", "Elke dag"],
  ["Every week", "Wöchentlich", "Toutes les semaines", "Cada semana", "Elke week"],
  ["Hard drive", "Festplatte", "Disque dur", "Disco duro", "Harde schijf"],
  // File Station
  ["New folder", "Neuer Ordner", "Nouveau dossier", "Nueva carpeta", "Nieuwe map"],
  ["Upload files…", "Dateien hochladen…", "Envoyer des fichiers…", "Subir archivos…", "Bestanden uploaden…"],
  ["Upload a folder…", "Ordner hochladen…", "Envoyer un dossier…", "Subir una carpeta…", "Map uploaden…"],
  ["Action", "Aktion", "Action", "Acción", "Actie"],
  ["Copy to…", "Kopieren nach…", "Copier vers…", "Copiar a…", "Kopiëren naar…"],
  ["Move to…", "Verschieben nach…", "Déplacer vers…", "Mover a…", "Verplaatsen naar…"],
  ["Copy to", "Kopieren nach", "Copier vers", "Copiar a", "Kopiëren naar"],
  ["Move to", "Verschieben nach", "Déplacer vers", "Mover a", "Verplaatsen naar"],
  ["Show hidden files", "Versteckte Dateien anzeigen", "Afficher les fichiers cachés", "Mostrar archivos ocultos", "Verborgen bestanden tonen"],
  ["File Type", "Dateityp", "Type de fichier", "Tipo de archivo", "Bestandstype"],
  ["Modified Date", "Änderungsdatum", "Date de modification", "Fecha de modificación", "Gewijzigd op"],
  ["Search in this folder", "In diesem Ordner suchen", "Rechercher dans ce dossier", "Buscar en esta carpeta", "Zoeken in deze map"],
  ["List / icons", "Liste / Symbole", "Liste / icônes", "Lista / iconos", "Lijst / pictogrammen"],
  ["Close search", "Suche schließen", "Fermer la recherche", "Cerrar búsqueda", "Zoeken sluiten"],
  // Package Center / containers
  ["Manual Install", "Manuelle Installation", "Installation manuelle", "Instalación manual", "Handmatige installatie"],
  ["All Packages", "Alle Pakete", "Tous les paquets", "Todos los paquetes", "Alle pakketten"],
  ["Community", "Community", "Communauté", "Comunidad", "Community"],
  ["Synology alternatives", "Synology-Alternativen", "Alternatives Synology", "Alternativas a Synology", "Synology-alternatieven"],
  ["Containers", "Container", "Conteneurs", "Contenedores", "Containers"],
  ["Auto-update", "Automatische Aktualisierung", "Mise à jour automatique", "Actualización automática", "Automatisch bijwerken"],
  ["Package Sources", "Paketquellen", "Sources de paquets", "Orígenes de paquetes", "Pakketbronnen"],
  ["Not compatible", "Nicht kompatibel", "Non compatible", "No compatible", "Niet compatibel"],
  ["Projects", "Projekte", "Projets", "Proyectos", "Projecten"],
  ["Registry", "Registry", "Registre", "Registro", "Register"],
  ["Run container", "Container ausführen", "Exécuter le conteneur", "Ejecutar contenedor", "Container uitvoeren"],
  ["Container name", "Containername", "Nom du conteneur", "Nombre del contenedor", "Containernaam"],
  ["Environment variables", "Umgebungsvariablen", "Variables d'environnement", "Variables de entorno", "Omgevingsvariabelen"],
  ["+ Create project", "+ Projekt erstellen", "+ Créer un projet", "+ Crear proyecto", "+ Project maken"],
  // Backup / snapshots
  ["+ Create backup task", "+ Sicherungsaufgabe erstellen", "+ Créer une tâche de sauvegarde", "+ Crear tarea de copia", "+ Back-uptaak maken"],
  ["Back up to", "Sichern nach", "Sauvegarder vers", "Copiar en", "Back-up maken naar"],
  ["Versions to keep", "Aufzubewahrende Versionen", "Versions à conserver", "Versiones a conservar", "Te bewaren versies"],
  ["Encryption password", "Verschlüsselungspasswort", "Mot de passe de chiffrement", "Contraseña de cifrado", "Versleutelingswachtwoord"],
  ["Browse & restore", "Durchsuchen & wiederherstellen", "Parcourir et restaurer", "Explorar y restaurar", "Bladeren en herstellen"],
  ["Replication", "Replikation", "Réplication", "Replicación", "Replicatie"],
  ["Receive replicas", "Replikate empfangen", "Recevoir des répliques", "Recibir réplicas", "Replica's ontvangen"],
  ["Restore to original location", "Am ursprünglichen Ort wiederherstellen", "Restaurer à l'emplacement d'origine", "Restaurar en la ubicación original", "Herstellen op oorspronkelijke locatie"],
  ["Restore as copy", "Als Kopie wiederherstellen", "Restaurer comme copie", "Restaurar como copia", "Herstellen als kopie"],
  ["Versions", "Versionen", "Versions", "Versiones", "Versies"],
  ["Latest", "Neueste", "Plus récente", "Más reciente", "Nieuwste"],
  // Personal
  ["Appearance", "Darstellung", "Apparence", "Apariencia", "Weergave"],
  ["Theme", "Design", "Thème", "Tema", "Thema"],
  ["Language", "Sprache", "Langue", "Idioma", "Taal"],
  ["Dark", "Dunkel", "Sombre", "Oscuro", "Donker"],
  ["Light", "Hell", "Clair", "Claro", "Licht"],
  ["Same as this computer", "Wie dieser Computer", "Comme cet ordinateur", "Igual que este equipo", "Zoals deze computer"],
  ["Turn on 2-step verification", "Bestätigung in zwei Schritten aktivieren", "Activer la validation en deux étapes", "Activar la verificación en dos pasos", "Verificatie in twee stappen inschakelen"],
  ["New backup codes", "Neue Backup-Codes", "Nouveaux codes de secours", "Nuevos códigos de respaldo", "Nieuwe back-upcodes"],
  ["Turn off", "Ausschalten", "Désactiver", "Desactivar", "Uitschakelen"],
  // Web Station
  ["Websites", "Websites", "Sites web", "Sitios web", "Websites"],
  ["Manage websites", "Websites verwalten", "Gérer les sites web", "Administrar sitios web", "Websites beheren"],
  ["Extensions", "Erweiterungen", "Extensions", "Extensiones", "Extensies"],
  ["Install Web Station", "Web Station installieren", "Installer Web Station", "Instalar Web Station", "Web Station installeren"],
  ["Turn on Web Station", "Web Station einschalten", "Activer Web Station", "Activar Web Station", "Web Station inschakelen"],
  ["Create website", "Website erstellen", "Créer un site web", "Crear sitio web", "Website maken"],
  // file types
  ["Image", "Bild", "Image", "Imagen", "Afbeelding"],
  ["Video", "Video", "Vidéo", "Vídeo", "Video"],
  ["Audio", "Audio", "Audio", "Audio", "Audio"],
  ["Archive", "Archiv", "Archive", "Archivo comprimido", "Archief"],
  ["PDF document", "PDF-Dokument", "Document PDF", "Documento PDF", "PDF-document"],
  ["Document", "Dokument", "Document", "Documento", "Document"],
  ["Spreadsheet", "Tabelle", "Feuille de calcul", "Hoja de cálculo", "Spreadsheet"],
  ["Presentation", "Präsentation", "Présentation", "Presentación", "Presentatie"],
  ["Text", "Text", "Texte", "Texto", "Tekst"],
  ["Code", "Code", "Code", "Código", "Code"],
  ["Program", "Programm", "Programme", "Programa", "Programma"],
  ["File", "Datei", "Fichier", "Archivo", "Bestand"],
  ["file", "Datei", "fichier", "archivo", "bestand"],
  ["Search settings", "Einstellungen durchsuchen", "Rechercher un paramètre", "Buscar ajustes", "Instellingen zoeken"],
  // SAN Manager
  ["SAN Manager", "SAN-Manager", "Gestionnaire SAN", "Administrador SAN", "SAN-beheer"],
  ["iSCSI targets", "iSCSI-Ziele", "Cibles iSCSI", "Destinos iSCSI", "iSCSI-doelen"],
  ["Create LUN", "LUN erstellen", "Créer un LUN", "Crear LUN", "LUN maken"],
  ["Create iSCSI target", "iSCSI-Ziel erstellen", "Créer une cible iSCSI", "Crear destino iSCSI", "iSCSI-doel maken"],
  ["Connect VMware ESXi", "VMware ESXi verbinden", "Connecter VMware ESXi", "Conectar VMware ESXi", "VMware ESXi verbinden"],
  ["Thin provisioning", "Thin Provisioning", "Allocation dynamique", "Aprovisionamiento ligero", "Thin provisioning"],
  ["Thick provisioning", "Thick Provisioning", "Allocation statique", "Aprovisionamiento grueso", "Thick provisioning"],
  ["Clone", "Klonen", "Cloner", "Clonar", "Klonen"],
  ["Used", "Belegt", "Utilisé", "Usado", "Gebruikt"],
  ["Target", "Ziel", "Cible", "Destino", "Doel"],
];

const I18N = {};
Object.keys(LANGS).forEach((code, i) => {
  if (!i) return;
  I18N[code] = Object.fromEntries(I18N_ROWS.filter((r) => r[i]).map((r) => [r[0], r[i]]));
});

function pickLang() {
  let v = "auto";
  try { v = localStorage.getItem("cyn-lang") || "auto"; } catch {}
  // (the NAS's default language, Control Panel > General > Language: remembered from the sign-in page)
  if (v === "auto") try { v = localStorage.getItem("cyn-lang-default") || "auto"; } catch {}
  if (v === "auto") v = (navigator.language || "en").slice(0, 2).toLowerCase();
  return LANGS[v] ? v : "en";
}
let LANG = pickLang();
document.documentElement.lang = LANG;

// Translate one UI string (exact match; leading/trailing spaces kept).
function t(s) {
  const d = I18N[LANG];
  if (!d || typeof s !== "string") return s;
  if (d[s]) return d[s];
  const m = s.match(/^(\s*)(.*?)(\s*)$/s);
  return m && d[m[2]] ? m[1] + d[m[2]] + m[3] : s;
}
const T_TAGS = new Set(["BUTTON", "H1", "H2", "H3", "H4", "TH", "LABEL", "OPTION", "SUMMARY", "LEGEND", "A", "P", "LI"]);
// help texts and notes are translated too (DIV/SPAN with one of these classes); <b>, <td> and
// plain spans hold data (names, sizes...) and are left alone
const T_CLASSES = /(^|\s)(muted|note|hero-title|err|cp-group-title|section-title|pc-group|pill)(\s|$)/;
function translatable(el, attrs) {
  return T_TAGS.has(el.tagName) || ((el.tagName === "DIV" || el.tagName === "SPAN") && T_CLASSES.test(attrs?.class || ""));
}

// Longer texts live in one file per language (js/i18n/<lang>.js), loaded only for the chosen language.
function i18nAdd(lang, table) { I18N[lang] = Object.assign(I18N[lang] || {}, table); }
if (LANG !== "en") document.write(`<script src="/static/js/i18n/${LANG}.js"><\/script>`);

// Static parts of index.html (sign-in form, menus)
function translatePage(root = document) {
  root.querySelectorAll("[data-t]").forEach((el) => { el.textContent = t(el.dataset.t || el.textContent.trim()); });
  root.querySelectorAll("[placeholder]").forEach((el) => el.setAttribute("placeholder", t(el.getAttribute("placeholder"))));
  root.querySelectorAll("[title]").forEach((el) => el.setAttribute("title", t(el.getAttribute("title"))));
}
