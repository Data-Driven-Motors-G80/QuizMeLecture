import os
import sys
from pathlib import Path
import argparse
from typing import List, Dict, Optional
import logging

# PDF processing
try:
    import PyPDF2
    import pdfplumber
except ImportError:
    print("PDF libraries not found. Install with: pip install PyPDF2 pdfplumber")

# PowerPoint processing
try:
    from pptx import Presentation
except ImportError:
    print("PowerPoint library not found. Install with: pip install python-pptx")

# Text processing
import re
import json
from datetime import datetime

class LectureScraper:
    def __init__(self, output_dir: str = "scraped_lectures"):
        """
        Initialize the lecture scraper.
        
        Args:
            output_dir: Directory to save extracted content
        """
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(exist_ok=True)
        
        # Setup logging
        logging.basicConfig(
            level=logging.INFO,
            format='%(asctime)s - %(levelname)s - %(message)s'
        )
        self.logger = logging.getLogger(__name__)
        
    def extract_from_pdf(self, file_path: str) -> Dict:
        """
        Extract text content from PDF files using multiple methods.
        
        Args:
            file_path: Path to the PDF file
            
        Returns:
            Dictionary containing extracted content
        """
        content = {
            'file_type': 'PDF',
            'file_path': file_path,
            'file_name': Path(file_path).name,
            'pages': [],
            'full_text': '',
            'metadata': {}
        }
        
        try:
            # Method 1: Try pdfplumber first (better for complex layouts)
            with pdfplumber.open(file_path) as pdf:
                content['metadata'] = pdf.metadata or {}
                
                for page_num, page in enumerate(pdf.pages, 1):
                    page_text = page.extract_text() or ""
                    
                    # Extract tables if present
                    tables = page.extract_tables()
                    table_text = ""
                    if tables:
                        for table in tables:
                            table_text += "\n[TABLE]\n"
                            for row in table:
                                if row:
                                    table_text += " | ".join(str(cell) if cell else "" for cell in row) + "\n"
                            table_text += "[/TABLE]\n"
                    
                    page_content = {
                        'page_number': page_num,
                        'text': page_text,
                        'tables': table_text,
                        'combined': page_text + table_text
                    }
                    
                    content['pages'].append(page_content)
                    content['full_text'] += page_content['combined'] + "\n\n"
                    
        except Exception as e:
            self.logger.warning(f"pdfplumber failed for {file_path}: {e}")
            
            # Fallback to PyPDF2
            try:
                with open(file_path, 'rb') as file:
                    pdf_reader = PyPDF2.PdfReader(file)
                    content['metadata'] = pdf_reader.metadata or {}
                    
                    for page_num, page in enumerate(pdf_reader.pages, 1):
                        page_text = page.extract_text()
                        
                        page_content = {
                            'page_number': page_num,
                            'text': page_text,
                            'tables': '',
                            'combined': page_text
                        }
                        
                        content['pages'].append(page_content)
                        content['full_text'] += page_text + "\n\n"
                        
            except Exception as e2:
                self.logger.error(f"Both PDF extraction methods failed for {file_path}: {e2}")
                content['error'] = str(e2)
        
        return content
    
    def extract_from_powerpoint(self, file_path: str) -> Dict:
        """
        Extract text content from PowerPoint files.
        
        Args:
            file_path: Path to the PowerPoint file
            
        Returns:
            Dictionary containing extracted content
        """
        content = {
            'file_type': 'PowerPoint',
            'file_path': file_path,
            'file_name': Path(file_path).name,
            'slides': [],
            'full_text': '',
            'metadata': {}
        }
        
        try:
            prs = Presentation(file_path)
            
            # Extract metadata
            core_props = prs.core_properties
            content['metadata'] = {
                'title': core_props.title,
                'author': core_props.author,
                'subject': core_props.subject,
                'created': str(core_props.created) if core_props.created else None,
                'modified': str(core_props.modified) if core_props.modified else None,
                'slide_count': len(prs.slides)
            }
            
            for slide_num, slide in enumerate(prs.slides, 1):
                slide_content = {
                    'slide_number': slide_num,
                    'title': '',
                    'text': '',
                    'notes': '',
                    'combined': ''
                }
                
                # Extract text from shapes
                slide_text = []
                for shape in slide.shapes:
                    if hasattr(shape, "text") and shape.text.strip():
                        text = shape.text.strip()
                        
                        # Process bullet points in this text block
                        formatted_text = self.format_bullet_points(text)
                        slide_text.append(formatted_text)
                        
                        # Try to identify title (usually the first text box or largest font)
                        if not slide_content['title'] and len(text) < 100 and not text.startswith('-'):
                            slide_content['title'] = text
                
                slide_content['text'] = "\n".join(slide_text)
                
                # Extract speaker notes
                if slide.has_notes_slide:
                    notes_slide = slide.notes_slide
                    if notes_slide.notes_text_frame:
                        slide_content['notes'] = notes_slide.notes_text_frame.text.strip()
                
                # Combine all text
                slide_content['combined'] = f"SLIDE {slide_num}\n"
                if slide_content['title']:
                    slide_content['combined'] += f"Title: {slide_content['title']}\n"
                if slide_content['text']:
                    slide_content['combined'] += f"Content: {slide_content['text']}\n"
                if slide_content['notes']:
                    slide_content['combined'] += f"Notes: {slide_content['notes']}\n"
                slide_content['combined'] += "\n"
                
                content['slides'].append(slide_content)
                content['full_text'] += slide_content['combined']
                
        except Exception as e:
            self.logger.error(f"Failed to extract from PowerPoint {file_path}: {e}")
            content['error'] = str(e)
            
        return content
    
    def clean_text(self, text: str) -> str:
        """
        Clean and normalize extracted text while preserving bullet points.
        
        Args:
            text: Raw text to clean
            
        Returns:
            Cleaned text with properly formatted bullet points
        """
        if not text:
            return ""
        
        # First, handle bullet points and list items
        text = self.format_bullet_points(text)
        
        # Remove excessive whitespace but preserve line breaks for bullets
        text = re.sub(r'[ \t]+', ' ', text)  # Only compress spaces and tabs, not newlines
        
        # Remove special characters that might cause issues but keep bullet symbols
        text = re.sub(r'[^\w\s\-.,!?;:()\[\]{}/"\'`~@#$%^&*+=<>|\\•·▪▫◦‣⁃∙]', '', text)
        
        # Normalize multiple line breaks but preserve single ones for bullets
        text = re.sub(r'\n\s*\n\s*\n+', '\n\n', text)
        
        return text.strip()
    
    def format_bullet_points(self, text: str) -> str:
        """
        Detect and properly format bullet points from extracted text.
        
        Args:
            text: Raw text that may contain bullet points
            
        Returns:
            Text with properly formatted bullet points
        """
        if not text:
            return ""
        
        # Common bullet point patterns
        bullet_patterns = [
            r'[•·▪▫◦‣⁃∙]\s*',  # Unicode bullet symbols
            r'[-*+]\s+',         # Dash, asterisk, plus bullets
            r'[\d]+\.\s+',       # Numbered lists (1. 2. 3.)
            r'[\d]+\)\s+',       # Numbered lists with parentheses (1) 2) 3))
            r'[a-zA-Z]\.\s+',    # Letter lists (a. b. c.)
            r'[a-zA-Z]\)\s+',    # Letter lists with parentheses (a) b) c))
            r'[ivx]+\.\s+',      # Roman numerals (i. ii. iii.)
        ]
        
        lines = text.split('\n')
        formatted_lines = []
        
        for line in lines:
            line = line.strip()
            if not line:
                formatted_lines.append('')
                continue
                
            # Check if line starts with any bullet pattern
            is_bullet = False
            for pattern in bullet_patterns:
                if re.match(pattern, line, re.IGNORECASE):
                    is_bullet = True
                    # Ensure the bullet point is on its own line
                    if not line.startswith('- '):
                        # Normalize to standard bullet format
                        cleaned_bullet = re.sub(pattern, '- ', line, count=1)
                        formatted_lines.append(cleaned_bullet)
                    else:
                        formatted_lines.append(line)
                    break
            
            if not is_bullet:
                # Check for implicit bullets (lines that seem like list items)
                # Look for patterns like short lines following other bullets
                if (len(formatted_lines) > 0 and 
                    formatted_lines[-1].strip().startswith('- ') and 
                    len(line) < 100 and 
                    not line.endswith('.') and
                    not line.endswith(':') and
                    len(line.split()) < 15):
                    formatted_lines.append(f"- {line}")
                else:
                    formatted_lines.append(line)
        
        return '\n'.join(formatted_lines)
    
    def save_content(self, content: Dict, format: str = 'json') -> str:
        """
        Save extracted content to file.
        
        Args:
            content: Extracted content dictionary
            format: Output format ('json', 'txt', 'md')
            
        Returns:
            Path to saved file
        """
        base_name = Path(content['file_name']).stem
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        
        if format == 'json':
            output_file = self.output_dir / f"{base_name}_{timestamp}.json"
            with open(output_file, 'w', encoding='utf-8') as f:
                json.dump(content, f, indent=2, ensure_ascii=False)
                
        elif format == 'txt':
            output_file = self.output_dir / f"{base_name}_{timestamp}.txt"
            with open(output_file, 'w', encoding='utf-8') as f:
                f.write(f"File: {content['file_name']}\n")
                f.write(f"Type: {content['file_type']}\n")
                f.write("=" * 50 + "\n\n")
                f.write(self.clean_text(content['full_text']))
                
        elif format == 'md':
            output_file = self.output_dir / f"{base_name}_{timestamp}.md"
            with open(output_file, 'w', encoding='utf-8') as f:
                f.write(f"# {content['file_name']}\n\n")
                f.write(f"**File Type:** {content['file_type']}\n\n")
                
                if content['file_type'] == 'PowerPoint':
                    for slide in content.get('slides', []):
                        f.write(f"## Slide {slide['slide_number']}\n\n")
                        if slide['title']:
                            f.write(f"**Title:** {slide['title']}\n\n")
                        if slide['text']:
                            f.write(f"{slide['text']}\n\n")
                        if slide['notes']:
                            f.write(f"**Speaker Notes:** {slide['notes']}\n\n")
                            
                elif content['file_type'] == 'PDF':
                    for page in content.get('pages', []):
                        f.write(f"## Page {page['page_number']}\n\n")
                        # Apply bullet point formatting to PDF content too
                        formatted_text = self.format_bullet_points(page['combined'])
                        f.write(f"{self.clean_text(formatted_text)}\n\n")
        
        return str(output_file)
    
    def scrape_file(self, file_path: str, output_format: str = 'json') -> Optional[str]:
        """
        Scrape a single file (PDF or PowerPoint).
        
        Args:
            file_path: Path to the file to scrape
            output_format: Format for output ('json', 'txt', 'md')
            
        Returns:
            Path to output file if successful, None otherwise
        """
        file_path = Path(file_path)
        
        if not file_path.exists():
            self.logger.error(f"File not found: {file_path}")
            return None
            
        self.logger.info(f"Processing: {file_path}")
        
        # Determine file type and extract content
        if file_path.suffix.lower() == '.pdf':
            content = self.extract_from_pdf(str(file_path))
        elif file_path.suffix.lower() in ['.pptx', '.ppt']:
            content = self.extract_from_powerpoint(str(file_path))
        else:
            self.logger.error(f"Unsupported file type: {file_path.suffix}")
            return None
        
        # Check if extraction was successful
        if 'error' in content:
            self.logger.error(f"Extraction failed for {file_path}: {content['error']}")
            return None
            
        if not content['full_text'].strip():
            self.logger.warning(f"No text content extracted from {file_path}")
            
        # Save content
        try:
            output_path = self.save_content(content, output_format)
            self.logger.info(f"Content saved to: {output_path}")
            return output_path
        except Exception as e:
            self.logger.error(f"Failed to save content: {e}")
            return None
    
    def scrape_directory(self, directory_path: str, output_format: str = 'json') -> List[str]:
        """
        Scrape all supported files in a directory.
        
        Args:
            directory_path: Path to directory containing lecture files
            output_format: Format for output files
            
        Returns:
            List of paths to generated output files
        """
        directory = Path(directory_path)
        
        if not directory.exists():
            self.logger.error(f"Directory not found: {directory}")
            return []
            
        # Find all supported files
        supported_extensions = ['.pdf', '.pptx', '.ppt']
        files = []
        
        for ext in supported_extensions:
            files.extend(directory.glob(f"**/*{ext}"))
            files.extend(directory.glob(f"**/*{ext.upper()}"))
        
        self.logger.info(f"Found {len(files)} supported files")
        
        output_files = []
        for file_path in files:
            output_path = self.scrape_file(str(file_path), output_format)
            if output_path:
                output_files.append(output_path)
                
        return output_files

def main():
    """
    Command line interface for the lecture scraper.
    """
    parser = argparse.ArgumentParser(description="Extract text from lecture files (PDF and PowerPoint)")
    parser.add_argument("input_path", help="Path to file or directory to scrape")
    parser.add_argument("--output-dir", default="scraped_lectures", help="Output directory")
    parser.add_argument("--format", choices=['json', 'txt', 'md'], default='json', help="Output format")
    parser.add_argument("--verbose", action="store_true", help="Enable verbose logging")
    
    args = parser.parse_args()
    
    if args.verbose:
        logging.getLogger().setLevel(logging.DEBUG)
    
    # Initialize scraper
    scraper = LectureScraper(args.output_dir)
    
    input_path = Path(args.input_path)
    
    if input_path.is_file():
        # Scrape single file
        output_path = scraper.scrape_file(str(input_path), args.format)
        if output_path:
            print(f"✅ Successfully scraped: {input_path}")
            print(f"📄 Output saved to: {output_path}")
        else:
            print(f"❌ Failed to scrape: {input_path}")
            sys.exit(1)
            
    elif input_path.is_dir():
        # Scrape directory
        output_paths = scraper.scrape_directory(str(input_path), args.format)
        print(f"✅ Successfully scraped {len(output_paths)} files")
        print(f"📁 Output directory: {scraper.output_dir}")
        
        if not output_paths:
            print("❌ No files were successfully processed")
            sys.exit(1)
    else:
        print(f"❌ Input path not found: {input_path}")
        sys.exit(1)

# Example usage functions
def example_usage():
    """
    Example of how to use the scraper programmatically.
    """
    # Initialize scraper
    scraper = LectureScraper("my_lecture_notes")
    
    # Scrape a single PDF
    pdf_content = scraper.extract_from_pdf("lecture1.pdf")
    print(f"Extracted {len(pdf_content['pages'])} pages from PDF")
    
    # Scrape a single PowerPoint
    ppt_content = scraper.extract_from_powerpoint("lecture2.pptx")
    print(f"Extracted {len(ppt_content['slides'])} slides from PowerPoint")
    
    # Save in different formats
    scraper.save_content(pdf_content, 'txt')
    scraper.save_content(ppt_content, 'md')
    
    # Scrape entire directory
    output_files = scraper.scrape_directory("./lectures", 'json')
    print(f"Processed {len(output_files)} files")

def search_content(scraped_dir: str, search_term: str):
    """
    Search through scraped content for specific terms.
    
    Args:
        scraped_dir: Directory containing scraped JSON files
        search_term: Term to search for
    """
    results = []
    
    for json_file in Path(scraped_dir).glob("*.json"):
        try:
            with open(json_file, 'r', encoding='utf-8') as f:
                content = json.load(f)
                
            # Search in full text
            if search_term.lower() in content['full_text'].lower():
                # Find specific locations
                if content['file_type'] == 'PowerPoint':
                    for slide in content['slides']:
                        if search_term.lower() in slide['combined'].lower():
                            results.append({
                                'file': content['file_name'],
                                'location': f"Slide {slide['slide_number']}",
                                'context': slide['combined'][:200] + "..."
                            })
                elif content['file_type'] == 'PDF':
                    for page in content['pages']:
                        if search_term.lower() in page['combined'].lower():
                            results.append({
                                'file': content['file_name'],
                                'location': f"Page {page['page_number']}",
                                'context': page['combined'][:200] + "..."
                            })
                            
        except Exception as e:
            print(f"Error searching {json_file}: {e}")
    
    return results

if __name__ == "__main__":
    main()

# Installation requirements (save as requirements.txt):
"""
PyPDF2==3.0.1
pdfplumber==0.10.3
python-pptx==0.6.21
"""