import os
import sys
from pathlib import Path
import argparse
from typing import List, Dict, Optional
import logging
from flask import Flask, request, jsonify
from flask_cors import CORS
from werkzeug.utils import secure_filename
import PyPDF2
import pdfplumber
from pptx import Presentation
import re
import json
from datetime import datetime

# --- Start Flask App Configuration ---
app = Flask(__name__)
# Enable CORS for all routes, allowing the HTML file to communicate with the backend
CORS(app) 

app.config['UPLOAD_FOLDER'] = 'uploads'
os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)

# Study agent (flashcards, quizzes, grading) lives under /study
from study_agent.web import bp as study_bp
app.register_blueprint(study_bp)
# --- End Flask App Configuration ---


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
            'full_text': '',
            'pages': []
        }
        
        try:
            full_text = []
            with pdfplumber.open(file_path) as pdf:
                for page_num, page in enumerate(pdf.pages):
                    page_text = page.extract_text()
                    full_text.append(page_text)
                    
                    content['pages'].append({
                        'page_number': page_num + 1,
                        'text': page_text if page_text else '',
                        'combined': page_text if page_text else ''
                    })
            
            content['full_text'] = ' '.join(full_text)
            
        except Exception as e:
            self.logger.error(f"Error processing PDF file {file_path}: {e}")
            content['error'] = str(e)
            
        return content

    def extract_from_powerpoint(self, file_path: str) -> Dict:
        """
        Extract content (text and notes) from a PowerPoint file.
        
        Args:
            file_path: Path to the PowerPoint file
            
        Returns:
            Dictionary containing extracted content
        """
        content = {
            'file_type': 'PowerPoint',
            'file_path': file_path,
            'file_name': Path(file_path).name,
            'full_text': '',
            'slides': []
        }
        
        try:
            prs = Presentation(file_path)
            full_text = []
            
            for slide_num, slide in enumerate(prs.slides):
                slide_text = ""
                for shape in slide.shapes:
                    if hasattr(shape, "text"):
                        slide_text += shape.text + " "

                slide_notes = ""
                if slide.has_notes_slide:
                    text_frame = slide.notes_slide.notes_text_frame
                    if text_frame is not None:
                        slide_notes = text_frame.text.strip()
                
                combined_text = (slide_text + " " + slide_notes).strip()
                full_text.append(combined_text)
                
                content['slides'].append({
                    'slide_number': slide_num + 1,
                    'title': slide_text, # Simplified, can be improved
                    'text': slide_text,
                    'notes': slide_notes,
                    'combined': combined_text
                })
            
            content['full_text'] = ' '.join(full_text)
            
        except Exception as e:
            self.logger.error(f"Error processing PowerPoint file {file_path}: {e}")
            content['error'] = str(e)
            
        return content

    def save_content_as_json(self, content: Dict):
        """
        Save extracted content as a JSON file.
        
        Args:
            content: Dictionary with the extracted content
        """
        if 'error' in content:
            self.logger.error(f"Cannot save file due to error: {content.get('file_name', 'Unknown')}")
            return
            
        file_name = Path(content['file_name']).stem
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        json_file_path = self.output_dir / f"{file_name}_{timestamp}.json"
        
        with open(json_file_path, 'w', encoding='utf-8') as f:
            json.dump(content, f, ensure_ascii=False, indent=4)
        
        self.logger.info(f"Content saved to {json_file_path}")
        
    def extract_and_save(self, file_path: str):
        """
        Wrapper to extract content from a file and save it.
        
        Args:
            file_path: Path to the file to process
        """
        file_extension = Path(file_path).suffix.lower()
        if file_extension == '.pdf':
            content = self.extract_from_pdf(file_path)
        elif file_extension in ['.pptx', '.ppt']:
            content = self.extract_from_powerpoint(file_path)
        else:
            self.logger.warning(f"Unsupported file type: {file_extension}")
            return None
        
        self.save_content_as_json(content)
        return content


# --- Flask Routes ---
scraper = LectureScraper()

@app.route('/')
def index():
    """
    Serves the main HTML page.
    """
    try:
        with open('index.html', 'r', encoding='utf-8') as f:
            return f.read()
    except FileNotFoundError:
        return "index.html not found", 404

@app.route('/upload', methods=['POST'])
def upload_file():
    """
    Handles file uploads from the front end, processes them, and returns a JSON response.
    """
    if 'file' not in request.files:
        return jsonify({'success': False, 'error': 'No file part in the request.'}), 400
    
    file = request.files['file']
    if file.filename == '':
        return jsonify({'success': False, 'error': 'No file selected.'}), 400
    
    if file:
        filename = secure_filename(file.filename)
        filepath = os.path.join(app.config['UPLOAD_FOLDER'], filename)
        
        try:
            file.save(filepath)
            
            content = None
            if filename.lower().endswith('.pdf'):
                content = scraper.extract_from_pdf(filepath)
            elif filename.lower().endswith(('.pptx', '.ppt')):
                content = scraper.extract_from_powerpoint(filepath)
            else:
                os.remove(filepath)
                return jsonify({'success': False, 'error': 'Unsupported file type.'}), 415

            # The content dictionary contains nested objects which Flask can't serialize directly
            # into a flat JSON structure. Returning the entire 'content' dictionary is a good way to send the data.
            # No need for content['success'] since we're using the HTTP status codes.
            if 'error' in content:
                os.remove(filepath)
                return jsonify({'success': False, 'error': content['error']}), 500
            else:
                os.remove(filepath)  # Clean up the file
                return jsonify({'success': True, 'data': content})

        except Exception as e:
            # Catch any unexpected errors during processing
            if os.path.exists(filepath):
                os.remove(filepath)
            scraper.logger.error(f"Server error: {e}")
            return jsonify({'success': False, 'error': f"Internal Server Error: {str(e)}"}), 500

@app.route('/process', methods=['POST'])
def process_files():
    """
    Processes uploaded files and returns extracted content.
    """
    try:
        data = request.get_json()
        if not data or 'files' not in data:
            return jsonify({'success': False, 'error': 'No files specified'}), 400
        
        files = data['files']
        format_type = data.get('format', 'json')
        
        results = []
        for file_info in files:
            try:
                # For now, we'll return a success response since files are processed during upload
                # In a real implementation, you might want to store file references and process them here
                results.append({
                    'success': True,
                    'file': file_info,
                    'message': 'File processed successfully'
                })
            except Exception as e:
                results.append({
                    'success': False,
                    'file': file_info,
                    'error': str(e)
                })
        
        return jsonify({
            'success': True,
            'results': results
        })
        
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/download/<filename>', methods=['GET'])
def download_file(filename):
    """
    Downloads a processed file.
    """
    try:
        # For now, we'll return a simple response since files are processed in memory
        # In a real implementation, you might want to store processed files and serve them
        return jsonify({
            'success': False,
            'error': 'Download functionality not yet implemented'
        }), 501
        
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500

# To run the app, use 'flask run' or 'python lecture_scraper.py'
if __name__ == '__main__':
    # Add a main function to be compatible with Flask and run a single app.
    app.run(debug=True)
