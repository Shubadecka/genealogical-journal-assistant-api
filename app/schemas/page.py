"""Page-related Pydantic schemas."""

from datetime import date, datetime
from uuid import UUID
from pydantic import BaseModel, Field, ConfigDict

from app.schemas.entry import EntryResponse


class PageResponse(BaseModel):
    """Schema for page data in responses."""
    
    id: UUID = Field(..., description="Page's unique identifier")
    image_url: str = Field(..., alias="imageUrl", description="Full URL to the image file")
    uploaded_date: date = Field(..., alias="date", description="Date the page was uploaded")
    page_start_date: date | None = Field(None, description="First journal date on this page")
    page_end_date: date | None = Field(None, description="Last journal date on this page")
    notes: str | None = Field(None, description="Optional notes about the page")
    page_status: str = Field(..., alias="status", description="Page status (pending or transcribed)")
    created_at: datetime = Field(..., alias="createdAt", description="Upload timestamp")
    
    model_config = ConfigDict(
        from_attributes=True,
        populate_by_name=True,
        json_schema_extra={
            "example": {
                "id": "123e4567-e89b-12d3-a456-426614174000",
                "imageUrl": "http://localhost:1442/uploads/page-123.jpg",
                "date": "2024-01-15",
                "page_start_date": "2024-01-15",
                "page_end_date": "2024-01-15",
                "notes": "Morning journal entry",
                "status": "pending",
                "createdAt": "2024-01-15T10:00:00Z"
            }
        }
    )


class SinglePageResponse(BaseModel):
    """Schema for single page response wrapper."""
    
    page: PageResponse = Field(..., description="The page data")
    
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "page": {
                    "id": "123e4567-e89b-12d3-a456-426614174000",
                    "imageUrl": "http://localhost:1442/uploads/page-123.jpg",
                    "date": "2024-01-15",
                    "page_start_date": None,
                    "page_end_date": None,
                    "notes": "Morning journal entry",
                    "status": "pending",
                    "createdAt": "2024-01-15T10:00:00Z"
                }
            }
        }
    )


class ProcessPageResponse(BaseModel):
    """Schema for the response after processing a page."""

    page: PageResponse = Field(..., description="The updated page (status: transcribed)")
    entries: list[EntryResponse] = Field(..., description="Entries created from this page")


class PageUpdateRequest(BaseModel):
    """Schema for updating a page's editable fields."""

    page_start_date: date | None = Field(None, description="Start date of the page (first entry date)")
    notes: str | None = Field(None, description="Optional notes about the page")


class PageRotateRequest(BaseModel):
    """Rotate the page image in quarter-turn steps relative to its current orientation."""

    delta_clockwise_degrees: int = Field(
        ...,
        alias="deltaClockwiseDegrees",
        description="90 or -90 for quarter turns; 180 or -180 for upside-down",
    )

    model_config = ConfigDict(populate_by_name=True)


class PageListResponse(BaseModel):
    """Schema for paginated page list response."""
    
    pages: list[PageResponse] = Field(..., description="List of pages")
    total: int = Field(..., description="Total number of pages")
    
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "pages": [
                    {
                        "id": "123e4567-e89b-12d3-a456-426614174000",
                        "imageUrl": "http://localhost:1442/uploads/page-123.jpg",
                        "date": "2024-01-15",
                        "page_start_date": None,
                        "page_end_date": None,
                        "notes": "Morning journal entry",
                        "status": "pending",
                        "createdAt": "2024-01-15T10:00:00Z"
                    }
                ],
                "total": 1
            }
        }
    )


class PageBatchUploadResponse(BaseModel):
    """Response for the batch upload endpoint, includes conversion flag."""

    pages: list[PageResponse] = Field(..., description="List of created pages")
    total: int = Field(..., description="Number of pages created")
    images_normalized_to_jpeg: bool = Field(
        False,
        alias="imagesNormalizedToJpeg",
        description="True when any uploaded image was converted from a non-JPEG format",
    )

    model_config = ConfigDict(
        populate_by_name=True,
    )
