#!/usr/bin/env python3
"""
Fetch Skills from GitHub Discussions and Generate Skills Registry

This script queries the GitHub GraphQL API to fetch all skills from the 
Google AI Edge Gallery discussions (Skills category) and generates a JSON 
registry file that can be used by the Android app for bulk skill import.

Requirements:
    - requests library: pip install requests
    - GitHub Personal Access Token with 'repo' and 'discussions' scopes

Usage:
    python fetch_skills.py --token YOUR_GITHUB_TOKEN --output skills_registry.json
"""

import argparse
import json
import re
import sys
from datetime import datetime
from typing import Any, Dict, List, Optional

import requests


class GitHubSkillsFetcher:
    """Fetches skills from GitHub Discussions and generates a registry."""

    GITHUB_API_URL = "https://api.github.com/graphql"
    REPO_OWNER = "google-ai-edge"
    REPO_NAME = "gallery"
    SKILLS_CATEGORY = "Skills"

    def __init__(self, token: str):
        """Initialize the fetcher with GitHub token.  
        
        Args:
            token: GitHub Personal Access Token with discussions:read scope
        """
        self.token = token
        self.headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        }
        self.skills: List[Dict[str, Any]] = []

    def query_graphql(self, query: str, variables: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Execute a GraphQL query against GitHub API.  
        
        Args:
            query: GraphQL query string
            variables: Query variables
            
        Returns:
            Response data dictionary
            
        Raises:
            Exception: If API request fails
        """
        payload = {"query": query}
        if variables:
            payload["variables"] = variables

        response = requests.post(self.GITHUB_API_URL, json=payload, headers=self.headers)

        if response.status_code != 200:
            raise Exception(f"GraphQL query failed: {response.status_code} - {response.text}")

        data = response.json()
        if "errors" in data:
            raise Exception(f"GraphQL error: {data['errors']}")

        return data.get("data", {})

    def get_skills_category_id(self) -> str:
        """Get the category ID for the Skills category.  
        
        Returns:
            Category ID string
        """
        query = """
        query {
            repository(owner: "%s", name: "%s") {
                discussionCategories(first: 10) {
                    nodes {
                        id
                        name
                    }
                }
            }
        }
        """ % (self.REPO_OWNER, self.REPO_NAME)

        data = self.query_graphql(query)
        categories = data.get("repository", {}).get("discussionCategories", {}).get("nodes", [])

        for category in categories:
            if category.get("name") == self.SKILLS_CATEGORY:
                return category.get("id")

        raise Exception(f"Category '{self.SKILLS_CATEGORY}' not found in discussions")

    def fetch_discussions(self, category_id: str, after_cursor: Optional[str] = None) -> tuple:
        """Fetch discussions from a specific category.  
        
        Args:
            category_id: Category ID to fetch from
            after_cursor: Pagination cursor
            
        Returns:
            Tuple of (discussions list, has_next_page, end_cursor)
        """
        query = """
        query($owner: String!, $repo: String!, $categoryId: ID!, $after: String) {
            repository(owner: $owner, name: $repo) {
                discussions(first: 100, categoryId: $categoryId, after: $after, orderBy: {field: CREATED_AT, direction: DESC}) {
                    pageInfo {
                        hasNextPage
                        endCursor
                    }
                    nodes {
                        id
                        number
                        title
                        body
                        url
                        author {
                            login
                        }
                        createdAt
                        updatedAt
                        comments(first: 50) {
                            nodes {
                                body
                                author {
                                    login
                                }
                            }
                        }
                    }
                }
            }
        }
        """

        variables = {
            "owner": self.REPO_OWNER,
            "repo": self.REPO_NAME,
            "categoryId": category_id,
            "after": after_cursor,
        }

        data = self.query_graphql(query, variables)
        discussions_data = data.get("repository", {}).get("discussions", {})

        discussions = discussions_data.get("nodes", [])
        page_info = discussions_data.get("pageInfo", {})

        return discussions, page_info.get("hasNextPage", False), page_info.get("endCursor")

    def extract_skill_metadata(self, discussion: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Extract skill metadata from a discussion post.  
        
        Args:
            discussion: Discussion data from GraphQL
            
        Returns:
            Skill metadata dictionary or None if invalid
        """
        title = discussion.get("title", "").strip()
        body = discussion.get("body", "").strip()
        url = discussion.get("url", "")

        # Look for repository link in body or comments
        repo_url = self._extract_repo_url(body)
        if not repo_url:
            # Check comments for repo URL
            comments = discussion.get("comments", {}).get("nodes", [])
            for comment in comments:
                repo_url = self._extract_repo_url(comment.get("body", ""))
                if repo_url:
                    break

        if not repo_url:
            print(f"⚠️  Skipping skill '{title}' - no repository URL found")
            return None

        # Parse repository owner and name
        repo_match = re.search(r"github\.com/([^/]+)/([^/\s]+)", repo_url)
        if not repo_match:
            print(f"⚠️  Skipping skill '{title}' - invalid repository URL")
            return None

        repo_owner, repo_name = repo_match.groups()

        skill_metadata = {
            "name": title,
            "description": body[:200] + ("..." if len(body) > 200 else ""),
            "discussionUrl": url,
            "discussionNumber": discussion.get("number"),
            "sourceRepo": f"https://github.com/{repo_owner}/{repo_name}",
            "sourceRepoOwner": repo_owner,
            "sourceRepoName": repo_name,
            "author": discussion.get("author", {}).get("login", "Unknown"),
            "createdAt": discussion.get("createdAt"),
            "updatedAt": discussion.get("updatedAt"),
            "version": "1.0.0",
            "status": "active",
        }

        return skill_metadata

    @staticmethod
    def _extract_repo_url(text: str) -> Optional[str]:
        """Extract GitHub repository URL from text.  
        
        Args:
            text: Text to search
            
        Returns:
            Repository URL or None
        """
        # Match various GitHub URL formats
        patterns = [
            r"https?://github\.com/[^/\s]+/[^/\s]+",
            r"\[.*?\]\((https?://github\.com/[^/\s]+/[^/\s)]+)\)",
        ]

        for pattern in patterns:
            match = re.search(pattern, text)
            if match:
                return match.group(1) if "(" in pattern else match.group(0)

        return None

    def fetch_all_skills(self) -> List[Dict[str, Any]]:
        """Fetch all skills from the discussions category.  
        
        Returns:
            List of skill metadata dictionaries
        """
        print("🔍 Fetching skills category ID...")
        category_id = self.get_skills_category_id()
        print(f"✅ Found category ID: {category_id}")

        self.skills = []
        after_cursor = None
        page_count = 0

        while True:
            page_count += 1
            print(f"\n📄 Fetching page {page_count}...")

            discussions, has_next_page, end_cursor = self.fetch_discussions(category_id, after_cursor)

            if not discussions:
                print("  No discussions found on this page.")
                break

            for discussion in discussions:
                skill = self.extract_skill_metadata(discussion)
                if skill:
                    self.skills.append(skill)
                    print(f"  ✅ Added skill: {skill['name']}")

            if not has_next_page:
                print(f"\n✨ Reached end of discussions (fetched {page_count} page(s))")
                break

            after_cursor = end_cursor

        return self.skills

    def generate_registry(self, output_file: str = "skills_registry.json") -> None:
        """Generate and save the skills registry JSON file.  
        
        Args:
            output_file: Output file path
        """
        registry = {
            "version": "1.0.0",
            "lastUpdated": datetime.now().isoformat(),
            "totalSkills": len(self.skills),
            "source": f"{self.REPO_OWNER}/{self.REPO_NAME}",
            "skills": self.skills,
        }

        with open(output_file, "w") as f:
            json.dump(registry, f, indent=2)

        print(f"\n💾 Skills registry saved to: {output_file}")
        print(f"📊 Total skills: {len(self.skills)}")


def main():
    """Main entry point."""
    parser = argparse.ArgumentParser(
        description="Fetch skills from GitHub Discussions and generate registry"
    )
    parser.add_argument(
        "--token",
        required=True,
        help="GitHub Personal Access Token (with 'repo' and 'discussions' scopes)",
    )
    parser.add_argument(
        "--output",
        default="skills_registry.json",
        help="Output file path for skills registry (default: skills_registry.json)",
    )
    parser.add_argument(
        "--repo-owner",
        default="google-ai-edge",
        help="Repository owner (default: google-ai-edge)",
    )
    parser.add_argument(
        "--repo-name",
        default="gallery",
        help="Repository name (default: gallery)",
    )

    args = parser.parse_args()

    try:
        # Update class variables if custom repo specified
        GitHubSkillsFetcher.REPO_OWNER = args.repo_owner
        GitHubSkillsFetcher.REPO_NAME = args.repo_name

        fetcher = GitHubSkillsFetcher(args.token)
        print(f"🚀 Starting skill fetch for {args.repo_owner}/{args.repo_name}...\n")
        
        fetcher.fetch_all_skills()
        fetcher.generate_registry(args.output)
        
        print("\n✨ Success! Registry ready for Android app integration.")
        
    except Exception as e:
        print(f"\n❌ Error: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()