"""Page service implementation."""

import os
import uuid
import logging
import aiofiles
from datetime import date
from uuid import UUID
from typing import Any

from fastapi import UploadFile

from app.interfaces.services.page_service import IPageService
from app.interfaces.repositories.page_repository import IPageRepository
from app.interfaces.repositories.entry_repository import IEntryRepository
from app.core.config import settings
from app.core.ollama_utils import ollama
from app.services.transcription_processing import TranscriptionProcessingService
from app.utils.image_to_jpeg import (
    apply_rotation_after_jpeg,
    convert_to_jpeg,
    rotate_jpeg_relative_90,
)

_transcription_processor = TranscriptionProcessingService()

logger = logging.getLogger("page_service")


class PageService(IPageService):
    """Service for page business logic."""
    
    def __init__(self, page_repository: IPageRepository, entry_repository: IEntryRepository | None = None):
        """
        Initialize the service with required repositories.
        
        Args:
            page_repository: Repository for page data access
            entry_repository: Repository for entry data access (used for auto-transcription)
        """
        self.page_repository = page_repository
        self.entry_repository = entry_repository
    
    async def _save_single_image(
        self,
        user_id: UUID,
        image: UploadFile,
        uploaded_date: date,
        page_start_date: date | None = None,
        rotation_clockwise_degrees: int = 0,
    ) -> tuple[dict[str, Any], bool]:
        """Validate, convert to JPEG, save to disk, and insert a page row.

        Returns ``(page_dict, was_already_jpeg)``.
        """
        if image.filename is None:
            raise ValueError("No image file provided")
        if rotation_clockwise_degrees not in (0, 90, 180, 270):
            raise ValueError("rotation must be 0, 90, 180, or 270")

        content = await image.read()
        if len(content) > settings.max_upload_size:
            raise ValueError(f"File too large. Maximum size: {settings.max_upload_size // (1024 * 1024)}MB")

        jpeg_bytes, was_jpeg = convert_to_jpeg(content)
        if rotation_clockwise_degrees:
            jpeg_bytes = apply_rotation_after_jpeg(jpeg_bytes, rotation_clockwise_degrees)

        unique_filename = f"{uuid.uuid4()}.jpeg"

        user_upload_dir = os.path.join(settings.upload_dir, str(user_id))
        os.makedirs(user_upload_dir, exist_ok=True)

        file_path = os.path.join(user_upload_dir, unique_filename)

        async with aiofiles.open(file_path, "wb") as f:
            await f.write(jpeg_bytes)

        relative_path = f"{user_id}/{unique_filename}"

        page = await self.page_repository.create(
            user_id=user_id,
            image_path=relative_path,
            uploaded_date=uploaded_date,
            page_start_date=page_start_date,
        )

        return {
            "id": page["id"],
            "image_url": self.get_image_url(page["image_path"]),
            "uploaded_date": page["uploaded_date"],
            "page_start_date": page["page_start_date"],
            "page_end_date": page["page_end_date"],
            "notes": page["notes"],
            "page_status": page["page_status"],
            "created_at": page["created_at"],
        }, was_jpeg

    async def upload_page(
        self,
        user_id: UUID,
        image: UploadFile,
        uploaded_date: date,
        page_start_date: date | None = None,
    ) -> dict[str, Any]:
        """Upload a single page image (legacy convenience wrapper)."""
        page, _was_jpeg = await self._save_single_image(
            user_id=user_id,
            image=image,
            uploaded_date=uploaded_date,
            page_start_date=page_start_date,
        )
        return page

    async def upload_pages_batch(
        self,
        user_id: UUID,
        images: list[UploadFile],
        uploaded_date: date,
        page_start_dates: list[date | None],
        rotations_clockwise_degrees: list[int] | None = None,
    ) -> tuple[list[dict[str, Any]], bool]:
        """Upload multiple page images in one batch.

        Returns ``(pages, any_converted)`` where *any_converted* is True
        when at least one image was not already JPEG.
        """
        if not images:
            raise ValueError("At least one image is required")
        if len(images) != len(page_start_dates):
            raise ValueError(
                f"Number of images ({len(images)}) must match number of "
                f"metadata entries ({len(page_start_dates)})"
            )
        rots = rotations_clockwise_degrees or [0] * len(images)
        if len(rots) != len(images):
            raise ValueError(
                f"Number of images ({len(images)}) must match number of rotation values ({len(rots)})"
            )

        pages: list[dict[str, Any]] = []
        any_converted = False
        for image, start_date, rotation in zip(images, page_start_dates, rots):
            page, was_jpeg = await self._save_single_image(
                user_id=user_id,
                image=image,
                uploaded_date=uploaded_date,
                page_start_date=start_date,
                rotation_clockwise_degrees=rotation,
            )
            pages.append(page)
            if not was_jpeg:
                any_converted = True
        return pages, any_converted

    async def rotate_page_image(
        self,
        page_id: UUID,
        user_id: UUID,
        delta_clockwise_degrees: int,
    ) -> dict[str, Any]:
        """Rotate the stored JPEG by ±90° or 180° clockwise (relative to current pixels)."""
        page = await self.page_repository.get_by_id(page_id, user_id)
        if page is None:
            raise ValueError("Page not found")

        full_path = os.path.join(settings.upload_dir, page["image_path"])
        if not os.path.isfile(full_path):
            raise ValueError("Image file not found")

        async with aiofiles.open(full_path, "rb") as f:
            data = await f.read()

        try:
            new_bytes = rotate_jpeg_relative_90(data, delta_clockwise_degrees)
        except ValueError as e:
            raise ValueError(str(e)) from e

        async with aiofiles.open(full_path, "wb") as f:
            await f.write(new_bytes)

        mtime_ns = int(os.path.getmtime(full_path) * 1_000_000_000)
        return {
            "id": page["id"],
            "image_url": self.get_image_url(page["image_path"], cache_bust=mtime_ns),
            "uploaded_date": page["uploaded_date"],
            "page_start_date": page["page_start_date"],
            "page_end_date": page["page_end_date"],
            "notes": page["notes"],
            "page_status": page["page_status"],
            "created_at": page["created_at"],
        }
    
    async def process_page(
        self,
        page_id: UUID,
        user_id: UUID,
    ) -> dict[str, Any]:
        """Run OCR and transcription processing on an existing page.

        Clears any existing entries for the page, creates new ones from the
        OCR + processing pipeline, and marks the page as transcribed.

        Returns a dict with keys 'page' and 'entries'.
        Raises ValueError if the page is not found or OCR yields no text.
        """
        if self.entry_repository is None:
            raise ValueError("Entry repository is required for processing")

        page = await self.page_repository.get_by_id(page_id, user_id)
        if page is None:
            raise ValueError("Page not found")

        full_path = os.path.join(settings.upload_dir, page["image_path"])
        logger.info("Process page starting: page_id=%s path=%s", page_id, full_path)

        raw_text = await ollama.ocr(full_path)
        if not raw_text:
            logger.error("Process page failed: OCR returned no text for page_id=%s", page_id)
            raise ValueError("OCR returned no text for this page")

        logger.info("OCR done for page_id=%s (%d chars), starting transcription split", page_id, len(raw_text))
        result = await _transcription_processor.process(raw_text, page["uploaded_date"])
        if not result or not result.entries:
            logger.error("Process page failed: transcription returned no entries for page_id=%s", page_id)
            raise ValueError("Transcription processing returned no entries")

        if page["page_status"] == "transcribed":
            logger.warning(
                "Page %s has already been transcribed. "
                "New entries will be appended — delete duplicates manually if needed.",
                page_id,
            )

        created_entries = []
        for parsed_entry in result.entries:
            entry = await self.entry_repository.create(
                user_id=user_id,
                page_id=page_id,
                entry_date=parsed_entry.entry_date,
                raw_ocr_transcription=parsed_entry.raw_ocr_transcription,
                embedding=parsed_entry.embedding,
            )
            created_entries.append(entry)

        update_kwargs: dict[str, Any] = {}
        if page["page_start_date"] is None:
            entry_dates = [e["entry_date"] for e in created_entries if e.get("entry_date")]
            if entry_dates:
                update_kwargs["page_start_date"] = min(entry_dates)

        page = await self.page_repository.update_status(
            page_id=page_id,
            user_id=user_id,
            page_status="transcribed",
            **update_kwargs,
        ) or page

        logger.info("Process page completed: page_id=%s entries=%d", page_id, len(created_entries))
        return {
            "page": {
                "id": page["id"],
                "image_url": self.get_image_url(page["image_path"]),
                "uploaded_date": page["uploaded_date"],
                "page_start_date": page["page_start_date"],
                "page_end_date": page["page_end_date"],
                "notes": page["notes"],
                "page_status": page["page_status"],
                "created_at": page["created_at"],
            },
            "entries": created_entries,
        }

    async def get_page(
        self,
        page_id: UUID,
        user_id: UUID
    ) -> dict[str, Any]:
        """Get a page by ID."""
        page = await self.page_repository.get_by_id(page_id, user_id)
        
        if page is None:
            raise ValueError("Page not found")
        
        return {
            "id": page["id"],
            "image_url": self.get_image_url(page["image_path"]),
            "uploaded_date": page["uploaded_date"],
            "page_start_date": page["page_start_date"],
            "page_end_date": page["page_end_date"],
            "notes": page["notes"],
            "page_status": page["page_status"],
            "created_at": page["created_at"],
        }
    
    async def delete_page(
        self,
        page_id: UUID,
        user_id: UUID
    ) -> None:
        """Delete a page and its image file."""
        # Get the image path before deleting
        image_path = await self.page_repository.get_image_path(page_id, user_id)
        
        if image_path is None:
            raise ValueError("Page not found")
        
        # Delete from database (cascades to entries)
        deleted = await self.page_repository.delete(page_id, user_id)
        
        if not deleted:
            raise ValueError("Failed to delete page")
        
        # Delete the image file
        full_path = os.path.join(settings.upload_dir, image_path)
        if os.path.exists(full_path):
            os.remove(full_path)
    
    async def update_page_status(
        self,
        page_id: UUID,
        user_id: UUID,
        page_status: str,
        page_start_date: date | None = None,
        page_end_date: date | None = None
    ) -> dict[str, Any]:
        """Update a page's status (used after transcription)."""
        # Validate status
        if page_status not in ("pending", "transcribed"):
            raise ValueError("Invalid page status")
        
        # Check if page exists
        if not await self.page_repository.exists(page_id, user_id):
            raise ValueError("Page not found")
        
        # Update the page
        page = await self.page_repository.update_status(
            page_id=page_id,
            user_id=user_id,
            page_status=page_status,
            page_start_date=page_start_date,
            page_end_date=page_end_date
        )
        
        if page is None:
            raise ValueError("Failed to update page")
        
        return {
            "id": page["id"],
            "image_url": self.get_image_url(page["image_path"]),
            "uploaded_date": page["uploaded_date"],
            "page_start_date": page["page_start_date"],
            "page_end_date": page["page_end_date"],
            "notes": page["notes"],
            "page_status": page["page_status"],
            "created_at": page["created_at"],
        }
    
    async def get_all_pages(
        self,
        user_id: UUID,
        start_date: date | None = None,
        end_date: date | None = None,
        sort_by: str = "page_start_date",
        filter_field: str = "page_start_date",
    ) -> list[dict[str, Any]]:
        """Get all pages for a user, with optional date range filter."""
        pages = await self.page_repository.get_all_by_user(
            user_id, start_date, end_date, sort_by=sort_by, filter_field=filter_field
        )
        return [
            {
                "id": p["id"],
                "image_url": self.get_image_url(p["image_path"]),
                "uploaded_date": p["uploaded_date"],
                "page_start_date": p["page_start_date"],
                "page_end_date": p["page_end_date"],
                "notes": p["notes"],
                "page_status": p["page_status"],
                "created_at": p["created_at"],
            }
            for p in pages
        ]

    async def update_page(
        self,
        page_id: UUID,
        user_id: UUID,
        page_start_date: date | None = None,
        notes: str | None = None,
    ) -> dict[str, Any]:
        """Update a page's editable fields (start date and/or notes)."""
        page = await self.page_repository.update_fields(
            page_id=page_id,
            user_id=user_id,
            page_start_date=page_start_date,
            notes=notes,
        )

        if page is None:
            raise ValueError("Page not found")

        return {
            "id": page["id"],
            "image_url": self.get_image_url(page["image_path"]),
            "uploaded_date": page["uploaded_date"],
            "page_start_date": page["page_start_date"],
            "page_end_date": page["page_end_date"],
            "notes": page["notes"],
            "page_status": page["page_status"],
            "created_at": page["created_at"],
        }

    def get_image_url(self, image_path: str, *, cache_bust: int | None = None) -> str:
        """Construct a root-relative URL for an image path."""
        url = f"/uploads/{image_path}"
        if cache_bust is not None:
            url = f"{url}?v={cache_bust}"
        return url
