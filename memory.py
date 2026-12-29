import os
import sqlite3
import uuid

DB_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "memory.db")


class NexusMemory:
    def __init__(self):
        os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
        self.db = sqlite3.connect(DB_PATH)
        self.db.row_factory = sqlite3.Row
        self._setup_database()

    def _setup_database(self):
        self.db.execute("""
            CREATE TABLE IF NOT EXISTS conversations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                timestamp DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        """)
        self.db.execute("""
            CREATE TABLE IF NOT EXISTS memories (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                content TEXT NOT NULL,
                timestamp DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        """)
        self.db.execute("""
            CREATE TABLE IF NOT EXISTS chat_sessions (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL DEFAULT 'Nova conversa',
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        """)

        columns = {
            row[1] for row in self.db.execute("PRAGMA table_info(conversations)")
        }
        if "session_id" not in columns:
            self.db.execute("ALTER TABLE conversations ADD COLUMN session_id TEXT")

        # Preserve mensagens antigas: elas ficam agrupadas em "Conversas anteriores".
        self.db.execute("""
            INSERT OR IGNORE INTO chat_sessions (id, title)
            SELECT 'legacy', 'Conversas anteriores'
            WHERE EXISTS (SELECT 1 FROM conversations WHERE session_id IS NULL)
        """)
        self.db.execute(
            "UPDATE conversations SET session_id = 'legacy' WHERE session_id IS NULL"
        )
        self.db.execute("""
            CREATE INDEX IF NOT EXISTS idx_conversations_session
            ON conversations(session_id, id)
        """)
        self.db.commit()

    def create_conversation(self, title="Nova conversa"):
        session_id = str(uuid.uuid4())
        self.db.execute(
            "INSERT INTO chat_sessions (id, title) VALUES (?, ?)",
            (session_id, title)
        )
        self.db.commit()
        return session_id

    def save_message(self, role, content, session_id=None):
        if session_id is None:
            session_id = self.create_conversation()
        self.db.execute(
            "INSERT INTO conversations (role, content, session_id) VALUES (?, ?, ?)",
            (role, content, session_id)
        )
        if role == "user":
            row = self.db.execute(
                "SELECT title FROM chat_sessions WHERE id = ?", (session_id,)
            ).fetchone()
            if row and row["title"] == "Nova conversa":
                title = " ".join(content.strip().split())[:42] or "Nova conversa"
                self.db.execute(
                    "UPDATE chat_sessions SET title = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (title, session_id)
                )
            else:
                self.db.execute(
                    "UPDATE chat_sessions SET updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (session_id,)
                )
        else:
            self.db.execute(
                "UPDATE chat_sessions SET updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (session_id,)
            )
        self.db.commit()

    def get_conversations(self, limit=200):
        return self.db.execute("""
            SELECT s.id, s.title, s.created_at, s.updated_at,
                   COUNT(c.id) AS message_count
            FROM chat_sessions s
            LEFT JOIN conversations c ON c.session_id = s.id
            GROUP BY s.id
            ORDER BY s.updated_at DESC, s.created_at DESC
            LIMIT ?
        """, (limit,)).fetchall()

    def get_history(self, limit=80, session_id=None):
        if session_id is None:
            rows = self.db.execute(
                "SELECT role, content FROM conversations ORDER BY id DESC LIMIT ?",
                (limit,)
            ).fetchall()
        else:
            rows = self.db.execute(
                "SELECT role, content FROM conversations WHERE session_id = ? ORDER BY id DESC LIMIT ?",
                (session_id, limit)
            ).fetchall()
        return [(row["role"], row["content"]) for row in reversed(rows)]

    def delete_conversation(self, session_id):
        """Apaga uma conversa e as mensagens dela. Devolve quantas mensagens saíram.

        Não mexe nas outras conversas nem nas memórias de longo prazo
        (tabela memories).
        """

        if not isinstance(session_id, str) or not session_id.strip():
            raise ValueError("Conversa inválida.")

        with self.db:  # as duas exclusões acontecem juntas, ou nenhuma
            messages = self.db.execute(
                "DELETE FROM conversations WHERE session_id = ?", (session_id,)
            ).rowcount
            self.db.execute(
                "DELETE FROM chat_sessions WHERE id = ?", (session_id,)
            )

        return messages

    def search_history(self, query, limit=12):
        ignored = {
            "que", "qual", "quais", "como", "quando", "onde", "uma", "umas",
            "uns", "dos", "das", "para", "com", "sobre", "meu", "minha",
            "meus", "minhas", "eu", "de", "do", "da", "the", "and", "for"
        }
        words = [
            word.strip(".,!?;:()[]{}\"'").lower()
            for word in query.split()
        ]
        words = [word for word in words if len(word) > 2 and word not in ignored]
        if not words:
            return []
        conditions = " OR ".join(["c.content LIKE ?"] * len(words))
        params = [f"%{word}%" for word in words]
        params.append(limit)
        return self.db.execute(f"""
            SELECT c.role, c.content, c.timestamp, c.session_id,
                   COALESCE(s.title, 'Conversa antiga') AS title
            FROM conversations c
            LEFT JOIN chat_sessions s ON s.id = c.session_id
            WHERE {conditions}
            ORDER BY c.id DESC
            LIMIT ?
        """, params).fetchall()

    def save_memory(self, content):
        self.db.execute(
            "INSERT INTO memories (content) VALUES (?)", (content,)
        )
        self.db.commit()

    def search_memories(self, query, limit=10):
        ignored = {
            "que", "qual", "quais", "como", "quando", "onde", "uma", "umas",
            "uns", "dos", "das", "para", "com", "sobre", "meu", "minha",
            "meus", "minhas", "eu", "de", "do", "da", "o", "a", "e"
        }
        words = [
            word.strip(".,!?;:()[]{}\"'").lower()
            for word in query.split()
        ]
        words = [word for word in words if len(word) > 2 and word not in ignored]
        if not words:
            return []
        conditions = " OR ".join(["content LIKE ?"] * len(words))
        params = [f"%{word}%" for word in words]
        params.append(limit)
        return self.db.execute(f"""
            SELECT id, content, timestamp FROM memories
            WHERE {conditions}
            ORDER BY id DESC LIMIT ?
        """, params).fetchall()

    def get_memories(self):
        return self.db.execute(
            "SELECT id, content FROM memories ORDER BY id DESC"
        ).fetchall()

    def close(self):
        self.db.close()
