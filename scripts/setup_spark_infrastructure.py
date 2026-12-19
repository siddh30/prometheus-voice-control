#!/usr/bin/env python3
"""
Spark Infrastructure Setup for Browser Agent

Sets up:
1. ChromaDB vector database for domain knowledge
2. SQLite learnings database (extends existing LearningStore)
3. Directory structure for domain knowledge files
4. Initial domain knowledge content

Usage:
    python scripts/setup_spark_infrastructure.py
"""

from __future__ import annotations

import sys
from pathlib import Path

# Add src to path
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from voicectl.core.learnings import LearningStore


def setup_directories(root: Path) -> None:
    """Create directory structure for domain knowledge and data."""
    dirs = [
        root / "docs" / "domain-knowledge",
        root / "data" / "vector-db",
        root / "data" / "learnings-db",
    ]
    
    for dir_path in dirs:
        dir_path.mkdir(parents=True, exist_ok=True)
        print(f"✓ Created directory: {dir_path}")


def setup_chromadb(root: Path) -> tuple:
    """Initialize ChromaDB for domain knowledge vector search."""
    try:
        import chromadb
        from chromadb.config import Settings
        
        # Create ChromaDB client
        client = chromadb.PersistentClient(
            path=str(root / "data" / "vector-db"),
            settings=Settings(
                anonymized_telemetry=False,
                allow_reset=True,
            )
        )
        
        # Create collection for domain knowledge
        collection = client.get_or_create_collection(
            name="domain_knowledge",
            metadata={"description": "Domain-specific knowledge for browser agent"}
        )
        
        print(f"✓ ChromaDB initialized at: {root / 'data' / 'vector-db'}")
        print(f"✓ Collection 'domain_knowledge' ready")
        
        return client, collection
        
    except ImportError:
        print("✗ ChromaDB not installed. Run: pip install chromadb")
        return None, None


def setup_learnings_db(root: Path) -> LearningStore:
    """Initialize the learnings database."""
    db_path = root / "data" / "learnings-db" / "learnings.db"
    store = LearningStore(db_path)
    print(f"✓ Learnings database initialized at: {db_path}")
    return store


def create_domain_knowledge_files(root: Path) -> None:
    """Create initial domain knowledge files with content."""
    domain_files = {
        "linkedin_job_search.md": """# LinkedIn Job Search Domain Knowledge

## Common Patterns
- Job search results are typically in a list format
- Filters are usually on the left sidebar
- Job cards contain: title, company, location, posted date
- "Easy Apply" jobs can be applied to directly
- Premium jobs require LinkedIn Premium

## Common Quirks
- Sometimes the page loads incrementally (infinite scroll)
- Filters may reset when navigating back
- Search results may be cached
- Some jobs require external application

## Best Practices
- Use search URL directly for better results
- Apply filters before searching
- Save searches for later
- Check "Easy Apply" first for faster applications
""",
        
        "linkedin_messaging.md": """# LinkedIn Messaging Domain Knowledge

## Common Patterns
- Messages are in a chat-like interface
- InMail messages have different formatting
- Message threads can be long
- Attachments and links are common

## Common Quirks
- Message loading can be slow
- Typing indicators may not always show
- Read receipts depend on recipient settings
- Some messages require clicking "Show more"

## Best Practices
- Keep messages concise
- Use proper formatting for readability
- Check for typos before sending
- Save drafts for important messages
""",
        
        "gmail_compose.md": """# Gmail Compose Domain Knowledge

## Common Patterns
- Compose button is usually top-left
- To/CC/BCC fields are standard
- Subject line is required
- Body is rich text editor

## Common Quirks
- Auto-save drafts every few seconds
- Suggestions appear as you type
- Attachments have size limits
- Some formats don't render well

## Best Practices
- Use descriptive subject lines
- Keep emails concise
- Proofread before sending
- Use formatting for important emails
""",
        
        "github_pr_review.md": """# GitHub PR Review Domain Knowledge

## Common Patterns
- PRs have: title, description, files changed, comments
- Reviews can be: approve, request changes, comment
- Files can be viewed side-by-side or unified
- Comments can be inline or general

## Common Quirks
- Large PRs may load slowly
- Diff view may not show all changes
- Comments may be collapsed
- Some files may be hidden

## Best Practices
- Review all files
- Leave constructive comments
- Use inline comments for specific issues
- Request changes for critical issues
""",
    }
    
    for filename, content in domain_files.items():
        file_path = root / "docs" / "domain-knowledge" / filename
        file_path.write_text(content)
        print(f"✓ Created domain knowledge file: {filename}")


def index_domain_knowledge(collection, root: Path) -> None:
    """Index domain knowledge files in ChromaDB."""
    try:
        from sentence_transformers import SentenceTransformer
        
        # Load embedding model
        print("Loading embedding model (this may take a moment)...")
        model = SentenceTransformer('all-MiniLM-L6-v2')
        
        # Index all domain knowledge files
        domain_dir = root / "docs" / "domain-knowledge"
        files = list(domain_dir.glob("*.md"))
        
        for file_path in files:
            content = file_path.read_text()
            embedding = model.encode(content).tolist()
            
            collection.upsert(
                documents=[content],
                embeddings=[embedding],
                metadatas=[{"source": file_path.name}],
                ids=[file_path.stem]
            )
            print(f"✓ Indexed: {file_path.name}")
        
        print(f"✓ Indexed {len(files)} domain knowledge files")
        
    except Exception as e:
        print(f"✗ Error indexing domain knowledge: {e}")


def main():
    """Main setup function."""
    root = Path(__file__).parent.parent
    
    print("=" * 60)
    print("Spark Infrastructure Setup for Browser Agent")
    print("=" * 60)
    print()
    
    # 1. Create directories
    print("1. Creating directory structure...")
    setup_directories(root)
    print()
    
    # 2. Create domain knowledge files
    print("2. Creating domain knowledge files...")
    create_domain_knowledge_files(root)
    print()
    
    # 3. Initialize ChromaDB
    print("3. Initializing ChromaDB...")
    client, collection = setup_chromadb(root)
    print()
    
    # 4. Initialize learnings database
    print("4. Initializing learnings database...")
    learnings_store = setup_learnings_db(root)
    print()
    
    # 5. Index domain knowledge
    if collection is not None:
        print("5. Indexing domain knowledge...")
        index_domain_knowledge(collection, root)
        print()
    
    print("=" * 60)
    print("✓ Infrastructure setup complete!")
    print("=" * 60)
    print()
    print("Next steps:")
    print("1. Run the browser agent test script")
    print("2. Verify telemetry in Phoenix")
    print("3. Test domain knowledge injection")
    print()


if __name__ == "__main__":
    main()